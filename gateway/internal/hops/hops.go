// Package hops is the gateway's end of the hop table (`deploy/uids.table`): which services may
// call it over its unix socket, and a listener that refuses any other uid before a byte is read.
//
// A callee names its callers by service; the table turns the names into uids; the kernel says
// which uid is on the other end of a connection (SO_PEERCRED). `core/util/hops.py` is the Python
// end of the same table, and `tests/deploy/test_hops.py` holds compose against it.
package hops

import (
	"context"
	"crypto/rand"
	"errors"
	"fmt"
	"net"
	"os"
	"path/filepath"
	"sort"
	"strconv"
	"strings"
	"syscall"
)

// HopDirEnv turns the hops on: set, the gateway listens on `<dir>/sentinel/sentinel.sock` and on no port.
const (
	HopDirEnv = "OPENASSIST_HOP_DIR"
	TableEnv  = "OPENASSIST_UID_TABLE"
	// DefaultTable is where compose mounts the table (`configs: uid_table`).
	DefaultTable = "/etc/openassist/uids.table"
)

// Hop is one `hop <caller> <callee> <transport> [reason]` row.
type Hop struct {
	Caller, Callee, Transport, Reason string
}

// Table is the parsed hop table: who is which uid, and who may call whom.
type Table struct {
	// Services is every party's uid: the `service` rows and the `host` rows.
	Services map[string]int
	// Hosts names the parties that are `host` rows: on the machine, outside compose (a room).
	Hosts map[string]bool
	// Group is the shared gid from the `group` row.
	Group int
	Hops  []Hop
}

// ParseTable reads the table text. A row it cannot read is an error naming its line, and a
// `unix` hop between parties with no uid is an error: there would be nothing to check.
func ParseTable(text string) (Table, error) {
	t := Table{Services: map[string]int{}, Hosts: map[string]bool{}}
	sawGroup := false
	for n, raw := range strings.Split(text, "\n") {
		line := raw
		if i := strings.Index(line, "#"); i >= 0 {
			line = line[:i]
		}
		words := strings.Fields(line)
		if len(words) == 0 {
			continue
		}
		switch words[0] {
		case "group":
			if len(words) < 2 {
				return Table{}, fmt.Errorf("uid table line %d: a group row needs a gid, got %q", n+1, raw)
			}
			gid, err := strconv.Atoi(words[1])
			if err != nil {
				return Table{}, fmt.Errorf("uid table line %d: %q is not a gid", n+1, words[1])
			}
			t.Group = gid
			sawGroup = true
		case "service":
			if len(words) < 3 {
				return Table{}, fmt.Errorf("uid table line %d: unreadable service row %q", n+1, raw)
			}
			uid, err := strconv.Atoi(words[2])
			if err != nil {
				return Table{}, fmt.Errorf("uid table line %d: %q is not a uid", n+1, words[2])
			}
			t.Services[words[1]] = uid
		case "host":
			if len(words) < 3 {
				return Table{}, fmt.Errorf("uid table line %d: unreadable host row %q", n+1, raw)
			}
			uid, err := strconv.Atoi(words[2])
			if err != nil {
				return Table{}, fmt.Errorf("uid table line %d: %q is not a uid", n+1, words[2])
			}
			if _, taken := t.Services[words[1]]; taken {
				return Table{}, fmt.Errorf("uid table line %d: %q is already a party in the table",
					n+1, words[1])
			}
			t.Services[words[1]] = uid
			t.Hosts[words[1]] = true
		case "hop":
			if len(words) < 4 {
				return Table{}, fmt.Errorf("uid table line %d: unreadable hop row %q", n+1, raw)
			}
			if words[3] != "unix" && words[3] != "tcp" {
				return Table{}, fmt.Errorf("uid table line %d: hop transport %q is not unix or tcp",
					n+1, words[3])
			}
			t.Hops = append(t.Hops, Hop{words[1], words[2], words[3], strings.Join(words[4:], " ")})
		}
	}
	if !sawGroup {
		return Table{}, fmt.Errorf("uid table: no group row")
	}
	for _, h := range t.Hops {
		_, callerKnown := t.Services[h.Caller]
		_, calleeKnown := t.Services[h.Callee]
		if h.Transport == "unix" && (!callerKnown || !calleeKnown) {
			return Table{}, fmt.Errorf("uid table: unix hop %s -> %s names a party with no service "+
				"row, so it has no uid to check", h.Caller, h.Callee)
		}
	}
	return t, nil
}

// LoadTable reads the table at the path OPENASSIST_UID_TABLE names, or where compose mounts it.
func LoadTable() (Table, error) {
	path := os.Getenv(TableEnv)
	if path == "" {
		path = DefaultTable
	}
	raw, err := os.ReadFile(path)
	if err != nil {
		return Table{}, fmt.Errorf("%s=%q cannot be read: %v", TableEnv, path, err)
	}
	return ParseTable(string(raw))
}

// CallersOf is caller name -> uid for the unix rows naming callee.
func (t Table) CallersOf(callee string) map[string]int {
	out := map[string]int{}
	for _, h := range t.Hops {
		if h.Callee == callee && h.Transport == "unix" {
			out[h.Caller] = t.Services[h.Caller]
		}
	}
	return out
}

// SocketPath is where a callee's socket sits: in a directory of its own inside the hop
// directory, which `deploy/volume-init.py` makes and only the callee can write.
func SocketPath(dir, callee string) string {
	return filepath.Join(dir, callee, callee+".sock")
}

// dirIdentity is a directory's device and inode.
type dirIdentity struct{ dev, ino uint64 }

// ownTheDirectory refuses a callee directory that another uid could create a name in: it must
// belong to this process and be writable by no one else. It is made (0750) only when absent,
// which is the host lane where no volume-init ran. It looks at a descriptor opened without
// following a link and returns the directory's identity, which sameDirectory compares after the
// bind so a directory swapped in between is caught.
func ownTheDirectory(dir, callee string) (dirIdentity, error) {
	if err := os.Mkdir(dir, 0o750); err != nil && !errors.Is(err, os.ErrExist) {
		return dirIdentity{}, fmt.Errorf("the %s socket directory %s cannot be made (%v); "+
			"deploy/volume-init.py makes it", callee, dir, err)
	}
	fd, err := syscall.Open(dir, syscall.O_RDONLY|syscall.O_DIRECTORY|syscall.O_NOFOLLOW, 0)
	if err != nil {
		return dirIdentity{}, fmt.Errorf("%s is not a directory we can open without following a "+
			"link (%v); another uid could squat the %s socket name there", dir, err, callee)
	}
	defer syscall.Close(fd)
	var st syscall.Stat_t
	if err := syscall.Fstat(fd, &st); err != nil {
		return dirIdentity{}, err
	}
	if int(st.Uid) != os.Getuid() || st.Mode&0o022 != 0 {
		return dirIdentity{}, fmt.Errorf("%s is not a directory owned by uid %d and closed to "+
			"every other writer (owner %d, mode %#o); another uid could squat the %s socket "+
			"name there", dir, os.Getuid(), st.Uid, st.Mode&0o7777, callee)
	}
	return dirIdentity{uint64(st.Dev), uint64(st.Ino)}, nil
}

// sameDirectory fails unless dir is still the directory ownTheDirectory checked.
func sameDirectory(dir string, want dirIdentity) error {
	var st syscall.Stat_t
	if err := syscall.Lstat(dir, &st); err != nil {
		return err
	}
	if (dirIdentity{uint64(st.Dev), uint64(st.Ino)}) != want {
		return fmt.Errorf("%s was replaced while the socket was being bound", dir)
	}
	return nil
}

type contextKey struct{}

// CallerFrom is the service the hop table names for this connection's peer, "" when the
// request did not arrive over a gated socket.
func CallerFrom(ctx context.Context) string {
	name, _ := ctx.Value(contextKey{}).(string)
	return name
}

// ConnContext is `http.Server.ConnContext`: it carries the caller the listener already
// named into every request on that connection.
func ConnContext(ctx context.Context, c net.Conn) context.Context {
	if p, ok := c.(*peerConn); ok {
		return WithCaller(ctx, p.caller)
	}
	return ctx
}

// WithCaller tags ctx with the service a gated connection was admitted as. ConnContext is the
// only production caller; a test that needs a request "from the socket" uses it too.
func WithCaller(ctx context.Context, name string) context.Context {
	return context.WithValue(ctx, contextKey{}, name)
}

// NamedConnForTest tags c as admitted for caller, as a gated listener would. A test that needs a
// connection "from the socket" uses it; no production code may call it (cmd/gateway/hops_forge_test.go holds that).
func NamedConnForTest(c net.Conn, caller string) net.Conn { return &peerConn{Conn: c, caller: caller} }

// Callers is the names of the services the table lists as unix callers of callee, sorted: the
// set of values CallerFrom can return on callee's own socket.
func (t Table) Callers(callee string) []string {
	var names []string
	for name := range t.CallersOf(callee) {
		names = append(names, name)
	}
	sort.Strings(names)
	return names
}

type peerConn struct {
	net.Conn
	caller string
}

type gatedListener struct {
	net.Listener
	allowed map[string]int
	logf    func(format string, args ...any)
	check   func(*net.UnixConn) (uint32, error)
}

// Accept returns only connections whose peer uid is in the allowed set; any other is closed
// before it is read, and a peer whose uid cannot be read at all is refused the same way.
func (l *gatedListener) Accept() (net.Conn, error) {
	for {
		conn, err := l.Listener.Accept()
		if err != nil {
			return nil, err
		}
		unix, ok := conn.(*net.UnixConn)
		if !ok {
			conn.Close()
			continue
		}
		uid, err := l.check(unix)
		if err != nil {
			l.logf("hop: refused a peer whose uid could not be read: %v", err)
			conn.Close()
			continue
		}
		name := ""
		for caller, want := range l.allowed {
			if int(uid) == want {
				name = caller
				break
			}
		}
		if name == "" {
			l.logf("hop: refused a peer at uid %d; the table lists %v", uid, l.allowed)
			conn.Close()
			continue
		}
		return &peerConn{Conn: conn, caller: name}, nil
	}
}

// Listen binds `<dir>/<callee>/<callee>.sock` (mode 0660, a stale socket replaced) and returns a
// listener that admits only the table's callers of callee.
func Listen(dir, callee string, t Table, logf func(string, ...any)) (net.Listener, error) {
	return listen(dir, callee, t, logf, PeerUID)
}

// beforeRename runs between binding the temporary socket and renaming it into place; a test
// seam for asserting the path is never absent in between.
var beforeRename = func(path string) {}

// afterRename runs between the rename and the check that the directory is still the one that was
// verified; a test seam for swapping the directory in that window.
var afterRename = func(path string) {}

// tempSuffix is the random part of a temporary socket name; a variable so a test can make the
// name collide.
var tempSuffix = func() (string, error) {
	var b [8]byte
	if _, err := rand.Read(b[:]); err != nil {
		return "", err
	}
	return fmt.Sprintf("%x", b), nil
}

// listenTemp binds a unix listener at a RANDOM temporary name beside path. With 64 random bits
// a name that is already taken means someone is squatting (or guessing), so it fails closed on
// the first try naming the path rather than retrying under a bound. It never removes a
// temporary path it did not just create. The name is checked against sun_path first: the suffix
// is what makes a long socket directory fail to bind, and that deserves its own message.
func listenTemp(path string) (net.Listener, string, error) {
	suffix, err := tempSuffix()
	if err != nil {
		return nil, "", err
	}
	tmp := fmt.Sprintf("%s.%s.tmp", path, suffix)
	if limit := len(syscall.RawSockaddrUnix{}.Path); len(tmp) >= limit {
		return nil, "", fmt.Errorf("the temporary socket path %s is %d bytes; a unix socket path "+
			"must be under %d: use a shorter %s", tmp, len(tmp), limit, HopDirEnv)
	}
	ln, err := net.Listen("unix", tmp)
	if err != nil {
		if errors.Is(err, syscall.EADDRINUSE) {
			return nil, "", fmt.Errorf("the temporary socket name %s is already taken: another "+
				"process is squatting beside %s", tmp, path)
		}
		return nil, "", err
	}
	return ln, tmp, nil
}

func listen(dir, callee string, t Table, logf func(string, ...any),
	check func(*net.UnixConn) (uint32, error)) (net.Listener, error) {
	allowed := t.CallersOf(callee)
	if len(allowed) == 0 {
		return nil, fmt.Errorf("%s is set but the hop table lists no unix caller of %s",
			HopDirEnv, callee)
	}
	if want, known := t.Services[callee]; known && os.Getuid() != want {
		return nil, fmt.Errorf("this process is uid %d and the table says %s is %d; its callers "+
			"would be checking the wrong service", os.Getuid(), callee, want)
	}
	path := SocketPath(dir, callee)
	if err := os.MkdirAll(dir, 0o750); err != nil {
		return nil, err
	}
	identity, err := ownTheDirectory(filepath.Dir(path), callee)
	if err != nil {
		return nil, err
	}
	// A socket something is listening on is another live callee; replacing it would orphan it
	// while its callers dial a dead path. One nothing listens on is a crashed run's, and goes.
	if probe, err := net.Dial("unix", path); err == nil {
		probe.Close()
		return nil, fmt.Errorf("another %s is already listening on %s", callee, path)
	}
	// BIND A TEMPORARY NAME, THEN rename(2) IT OVER THE PATH. Removing a dead socket and then
	// binding leaves a moment when the path is absent, and a squatter could bind the name in that
	// gap and the next start would then crash-loop on "another is already listening". A rename
	// replaces the old inode in one step, so the path is never absent, and the directory is this
	// uid's alone (checked above), so no other uid can have put a name in it.
	ln, tmp, err := listenTemp(path)
	if err != nil {
		return nil, err
	}
	// THE FILE OUTLIVES THE LISTENER. Closing a UnixListener unlinks its path, and in the gap
	// before the next start another uid could bind the name first. Left in place, the
	// inode in this uid's own directory can only be replaced by this uid, and the next start
	// renames over it once nothing listens on it.
	if ul, ok := ln.(*net.UnixListener); ok {
		ul.SetUnlinkOnClose(false)
	}
	if err := os.Chmod(tmp, 0o660); err != nil {
		ln.Close()
		os.Remove(tmp)
		return nil, err
	}
	beforeRename(path)
	if err := os.Rename(tmp, path); err != nil {
		ln.Close()
		os.Remove(tmp)
		return nil, err
	}
	afterRename(path)
	if err := sameDirectory(filepath.Dir(path), identity); err != nil {
		ln.Close()
		return nil, err
	}
	return &gatedListener{Listener: ln, allowed: allowed, logf: logf, check: check}, nil
}

// DialVerified dials callee's socket in dir and returns the connection only if the process
// holding it is the uid the table gives callee; otherwise it closes it and says so. The caller's
// half of the wall, for a client that is not the Python hop transport.
func DialVerified(ctx context.Context, dir, callee string, t Table) (net.Conn, error) {
	return dialVerified(ctx, dir, callee, t, PeerUID)
}

func dialVerified(ctx context.Context, dir, callee string, t Table,
	check func(*net.UnixConn) (uint32, error)) (net.Conn, error) {
	want, known := t.Services[callee]
	if !known {
		return nil, fmt.Errorf("the hop table has no service %q", callee)
	}
	var d net.Dialer
	conn, err := d.DialContext(ctx, "unix", SocketPath(dir, callee))
	if err != nil {
		return nil, err
	}
	unix, ok := conn.(*net.UnixConn)
	if !ok {
		conn.Close()
		return nil, fmt.Errorf("the %s socket did not yield a unix connection", callee)
	}
	uid, err := check(unix)
	if err != nil {
		conn.Close()
		return nil, fmt.Errorf("the %s socket's holder could not be named: %v", callee, err)
	}
	if int(uid) != want {
		conn.Close()
		return nil, fmt.Errorf("the %s socket is held by uid %d, not the %d the table gives it",
			callee, uid, want)
	}
	return conn, nil
}
