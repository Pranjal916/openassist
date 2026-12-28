package hops

import (
	"context"
	"fmt"
	"io"
	"net"
	"net/http"
	"openassist/gateway/internal/attacks"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

func table(calleeUID, callerUID int) Table {
	t, err := ParseTable(fmt.Sprintf("group 1\nservice callee %d\nservice caller %d\nhop caller callee unix\n",
		calleeUID, callerUID))
	if err != nil {
		panic(err)
	}
	return t
}

// serve runs an HTTP server behind the gate and returns the socket path and a counter of the
// requests its handler actually saw.
func serve(t *testing.T, tab Table, check func(*net.UnixConn) (uint32, error)) (string, *int) {
	t.Helper()
	dir, err := os.MkdirTemp("/tmp", "hop")
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { os.RemoveAll(dir) })
	ln, err := listen(dir, "callee", tab, t.Logf, check)
	if err != nil {
		t.Fatal(err)
	}
	seen := 0
	srv := &http.Server{ConnContext: ConnContext, Handler: http.HandlerFunc(
		func(w http.ResponseWriter, r *http.Request) {
			seen++
			fmt.Fprint(w, CallerFrom(r.Context()))
		})}
	go srv.Serve(ln)
	t.Cleanup(func() { srv.Close() })
	return SocketPath(dir, "callee"), &seen
}

// ask sends one request and reports (answered body, answered).
func ask(t *testing.T, path string) (string, bool) {
	t.Helper()
	conn, err := net.DialTimeout("unix", path, 3*time.Second)
	if err != nil {
		t.Fatal(err)
	}
	defer conn.Close()
	conn.SetDeadline(time.Now().Add(3 * time.Second))
	fmt.Fprint(conn, "GET / HTTP/1.1\r\nHost: callee\r\nConnection: close\r\n\r\n")
	raw, _ := io.ReadAll(conn)
	if !strings.HasPrefix(string(raw), "HTTP/1.1 200") {
		return string(raw), false
	}
	return raw2body(string(raw)), true
}

func raw2body(raw string) string {
	_, body, _ := strings.Cut(raw, "\r\n\r\n")
	return body
}

// THE WALL: a peer at a uid the table does not list is refused and the handler never runs.
func TestAPeerAtAUidTheTableDoesNotListIsRefused(t *testing.T) {
	path, seen := serve(t, table(os.Getuid(), os.Getuid()+1), PeerUID)
	if body, answered := ask(t, path); answered || body != "" {
		t.Fatalf("a wrong-uid peer was answered: %q", body)
	}
	if *seen != 0 {
		t.Fatalf("the handler saw %d request(s) from a refused peer", *seen)
	}
	attacks.Check(t, "idn-05", !t.Failed())
}

// NEGATIVE CONTROL: the listed uid is admitted, and the request carries the name the table gave it.
func TestTheListedUidIsAdmittedAndNamed(t *testing.T) {
	path, _ := serve(t, table(os.Getuid(), os.Getuid()), PeerUID)
	body, answered := ask(t, path)
	if !answered || !strings.HasSuffix(body, "caller") {
		t.Fatalf("the listed peer was not admitted as 'caller': %q answered=%v", body, answered)
	}
}

// MUTATION: with the check removed the wrong uid IS admitted, so the wall above has teeth.
func TestTheWallFailsWhenTheCheckIsRemoved(t *testing.T) {
	removed := func(*net.UnixConn) (uint32, error) { return uint32(os.Getuid() + 1), nil }
	path, _ := serve(t, table(os.Getuid(), os.Getuid()+1), removed)
	if _, answered := ask(t, path); !answered {
		t.Fatal("with the uid check bypassed the wrong-uid peer should have been answered")
	}
}

func TestAPeerWhoseUidCannotBeReadIsRefused(t *testing.T) {
	broken := func(*net.UnixConn) (uint32, error) { return 0, fmt.Errorf("no credentials") }
	path, seen := serve(t, table(os.Getuid(), os.Getuid()), broken)
	if _, answered := ask(t, path); answered || *seen != 0 {
		t.Fatal("a peer the gate could not identify was answered")
	}
}

func TestACalleeRefusesToListenAsAUidTheTableDoesNotGiveIt(t *testing.T) {
	dir, _ := os.MkdirTemp("/tmp", "hop")
	defer os.RemoveAll(dir)
	if _, err := Listen(dir, "callee", table(os.Getuid()+1, os.Getuid()), t.Logf); err == nil ||
		!strings.Contains(err.Error(), "callee") {
		t.Fatalf("listened as the wrong uid: %v", err)
	}
	empty, _ := ParseTable("group 1\nservice callee 5\nhop browser callee tcp the browser\n")
	if _, err := Listen(dir, "callee", empty, t.Logf); err == nil ||
		!strings.Contains(err.Error(), "no unix caller") {
		t.Fatalf("listened with no unix caller: %v", err)
	}
}

func TestParseTableNamesTheRowThatIsWrong(t *testing.T) {
	for text, want := range map[string]string{
		"group 1\nservice a 1\nhop a a udp\n":  `hop transport "udp"`,
		"group 1\nservice a 1\nhop b a unix\n": "no service row",
		"service a 1\n":                        "no group row",
	} {
		if _, err := ParseTable(text); err == nil || !strings.Contains(err.Error(), want) {
			t.Errorf("%q: got %v, want %q", text, err, want)
		}
	}
}

func TestASecondCalleeDoesNotTakeALiveOnesSocketButReplacesADeadOnes(t *testing.T) {
	dir, _ := os.MkdirTemp("/tmp", "hop")
	defer os.RemoveAll(dir)
	tab := table(os.Getuid(), os.Getuid())
	live, err := Listen(dir, "callee", tab, t.Logf)
	if err != nil {
		t.Fatal(err)
	}
	if _, err := Listen(dir, "callee", tab, t.Logf); err == nil ||
		!strings.Contains(err.Error(), "already listening") {
		t.Fatalf("a live socket was taken: %v", err)
	}
	live.Close()
	// THE FILE SURVIVES CLOSE (no unlink window for a squatter) and, with nothing listening,
	// the next start replaces it.
	if _, err := os.Lstat(SocketPath(dir, "callee")); err != nil {
		t.Fatalf("closing the listener removed its socket file: %v", err)
	}
	again, err := Listen(dir, "callee", tab, t.Logf)
	if err != nil {
		t.Fatalf("a dead socket was not replaced: %v", err)
	}
	again.Close()
}

func TestAVerifiedDialRefusesASocketAnotherUidHolds(t *testing.T) {
	path, _ := serve(t, table(os.Getuid(), os.Getuid()), PeerUID)
	dir := filepath.Dir(filepath.Dir(path))
	ctx := context.Background()
	if c, err := dialVerified(ctx, dir, "callee", table(os.Getuid(), os.Getuid()), PeerUID); err != nil {
		t.Fatalf("the right uid was refused: %v", err)
	} else {
		c.Close()
	}
	_, err := dialVerified(ctx, dir, "callee", table(os.Getuid()+1, os.Getuid()), PeerUID)
	if err == nil || !strings.Contains(err.Error(), "not the") {
		t.Fatalf("a socket held by another uid was accepted: %v", err)
	}
	attacks.Check(t, "idn-05", !t.Failed())
}

func TestCallersNamesTheUnixCallersSortedAndSkipsTCP(t *testing.T) {
	tab, err := ParseTable("group 1\nservice a 1\nservice b 2\nservice c 3\n" +
		"hop c b unix\nhop a b unix\nhop browser b tcp why\nhop a c unix\n")
	if err != nil {
		t.Fatal(err)
	}
	got := strings.Join(tab.Callers("b"), ",")
	if got != "a,c" {
		t.Errorf("Callers(b) = %q, want a,c", got)
	}
	if n := len(tab.Callers("nobody")); n != 0 {
		t.Errorf("Callers(nobody) = %d names", n)
	}
	if CallerFrom(WithCaller(context.Background(), "a")) != "a" {
		t.Error("WithCaller did not round-trip through CallerFrom")
	}
}

// A restart never opens a window in which the socket path is absent: the dead socket is still
// there when the new one is bound, and is replaced by a rename. No temporary name is left.
func TestARestartNeverLeavesTheSocketPathAbsent(t *testing.T) {
	dir, _ := os.MkdirTemp("/tmp", "hop")
	defer os.RemoveAll(dir)
	tab := table(os.Getuid(), os.Getuid())
	first, err := Listen(dir, "callee", tab, t.Logf)
	if err != nil {
		t.Fatal(err)
	}
	first.Close()
	path := SocketPath(dir, "callee")
	before, err := os.Lstat(path)
	if err != nil {
		t.Fatal(err)
	}
	var presentAtBind bool
	beforeRename = func(p string) { _, e := os.Lstat(p); presentAtBind = e == nil }
	defer func() { beforeRename = func(string) {} }()
	again, err := Listen(dir, "callee", tab, t.Logf)
	if err != nil {
		t.Fatal(err)
	}
	defer again.Close()
	if !presentAtBind {
		t.Fatal("the socket path was absent while the new socket was being bound")
	}
	after, err := os.Lstat(path)
	if err != nil || os.SameFile(before, after) {
		t.Fatalf("the dead socket was not replaced (err=%v)", err)
	}
	entries, _ := os.ReadDir(dir)
	if len(entries) != 1 {
		t.Fatalf("a temporary socket name was left behind: %v", entries)
	}
}

// A temporary name another process already holds fails the start on the first try, naming the
// path, and the squatter's file is left alone.
func TestATakenTemporaryNameFailsClosedNamingThePathAndIsNeverRemoved(t *testing.T) {
	dir, _ := os.MkdirTemp("/tmp", "hop")
	defer os.RemoveAll(dir)
	tab := table(os.Getuid(), os.Getuid())
	path := SocketPath(dir, "callee")
	if err := os.Mkdir(filepath.Dir(path), 0o750); err != nil {
		t.Fatal(err)
	}
	squat, err := net.Listen("unix", path+".aa.tmp")
	if err != nil {
		t.Fatal(err)
	}
	defer squat.Close()
	orig := tempSuffix
	defer func() { tempSuffix = orig }()
	tempSuffix = func() (string, error) { return "aa", nil }
	if _, err := Listen(dir, "callee", tab, t.Logf); err == nil ||
		!strings.Contains(err.Error(), path+".aa.tmp") || !strings.Contains(err.Error(), "squatting") {
		t.Fatalf("a taken name was not refused by name: %v", err)
	}
	if _, err := os.Lstat(path + ".aa.tmp"); err != nil {
		t.Fatalf("the squatter's file was removed: %v", err)
	}
	tempSuffix = orig // control: a fresh name starts
	ln, err := Listen(dir, "callee", tab, t.Logf)
	if err != nil {
		t.Fatalf("control: %v", err)
	}
	ln.Close()
}

func TestATooLongSocketDirectoryIsNamedNotLeftToABareBindError(t *testing.T) {
	long := "/tmp/" + strings.Repeat("d", 120)
	if _, _, err := listenTemp(long + "/callee/callee.sock"); err == nil || !strings.Contains(err.Error(), "must be under") {
		t.Fatalf("a too-long path was not named: %v", err)
	}
}

// A callee has a directory of its own inside the hop directory, and Listen refuses one another
// uid could create a name in: that is the squat a shared directory allowed.
func TestACalleeLivesInADirectoryOfItsOwn(t *testing.T) {
	dir, _ := os.MkdirTemp("/tmp", "hop")
	defer os.RemoveAll(dir)
	if got, want := SocketPath("/run/hops", "vault"), "/run/hops/vault/vault.sock"; got != want {
		t.Fatalf("socket path %q, want %q", got, want)
	}
	ln, err := Listen(dir, "callee", table(os.Getuid(), os.Getuid()), t.Logf)
	if err != nil {
		t.Fatal(err)
	}
	ln.Close()
	entries, _ := os.ReadDir(dir)
	if len(entries) != 1 || entries[0].Name() != "callee" || !entries[0].IsDir() {
		t.Fatalf("the hop directory holds %v, want only callee/", entries)
	}
}

func TestACalleeDirectoryAnotherUidCouldWriteIsRefused(t *testing.T) {
	tab := table(os.Getuid(), os.Getuid())
	for _, mode := range []os.FileMode{0o770, 0o757, 0o722} {
		dir, _ := os.MkdirTemp("/tmp", "hop")
		defer os.RemoveAll(dir)
		calleeDir := dir + "/callee"
		if err := os.Mkdir(calleeDir, 0o700); err != nil {
			t.Fatal(err)
		}
		if err := os.Chmod(calleeDir, mode); err != nil {
			t.Fatal(err)
		}
		if _, err := Listen(dir, "callee", tab, t.Logf); err == nil || !strings.Contains(err.Error(), "squat") {
			t.Fatalf("mode %v: a directory the agent could write was served from: %v", mode, err)
		}
		if err := os.Chmod(calleeDir, 0o750); err != nil { // control: closed, it starts
			t.Fatal(err)
		}
		ln, err := Listen(dir, "callee", tab, t.Logf)
		if err != nil {
			t.Fatalf("control: %v", err)
		}
		ln.Close()
	}
}

func TestACalleeDirectoryThatIsASymlinkIsRefused(t *testing.T) {
	dir, _ := os.MkdirTemp("/tmp", "hop")
	elsewhere, _ := os.MkdirTemp("/tmp", "hop")
	defer os.RemoveAll(dir)
	defer os.RemoveAll(elsewhere)
	if err := os.Symlink(elsewhere, dir+"/callee"); err != nil {
		t.Fatal(err)
	}
	if _, err := Listen(dir, "callee", table(os.Getuid(), os.Getuid()), t.Logf); err == nil {
		t.Fatal("a symlinked callee directory was served from")
	}
}

func TestADirectorySwappedAfterTheCheckIsCaught(t *testing.T) {
	dir, _ := os.MkdirTemp("/tmp", "hop")
	defer os.RemoveAll(dir)
	calleeDir := dir + "/callee"
	identity, err := ownTheDirectory(calleeDir, "callee")
	if err != nil {
		t.Fatal(err)
	}
	if err := sameDirectory(calleeDir, identity); err != nil { // control: no swap
		t.Fatalf("an unchanged directory was refused: %v", err)
	}
	if err := os.Rename(calleeDir, calleeDir+".moved"); err != nil {
		t.Fatal(err)
	}
	if err := os.Mkdir(calleeDir, 0o750); err != nil {
		t.Fatal(err)
	}
	if err := sameDirectory(calleeDir, identity); err == nil || !strings.Contains(err.Error(), "replaced") {
		t.Fatalf("a swapped directory was accepted: %v", err)
	}
}

// THE LISTEN ITSELF CATCHES A DIRECTORY SWAPPED AFTER THE BIND: the swap happens between the
// rename and the check, so deleting the check from listen fails this and not the unit above.
func TestListenRefusesADirectorySwappedBetweenTheBindAndTheCheck(t *testing.T) {
	dir, _ := os.MkdirTemp("/tmp", "hop")
	defer os.RemoveAll(dir)
	tab := table(os.Getuid(), os.Getuid())
	// control: no swap, listen succeeds
	ok, err := Listen(dir, "callee", tab, t.Logf)
	if err != nil {
		t.Fatalf("control: %v", err)
	}
	ok.Close()
	afterRename = func(p string) {
		d := filepath.Dir(p)
		if err := os.Rename(d, d+".moved"); err != nil {
			t.Error(err)
			return
		}
		if err := os.Mkdir(d, 0o750); err != nil {
			t.Error(err)
		}
	}
	defer func() { afterRename = func(string) {} }()
	if l, err := Listen(dir, "callee", tab, t.Logf); err == nil || !strings.Contains(err.Error(), "replaced") {
		if l != nil {
			l.Close()
		}
		t.Fatalf("a directory swapped after the bind was served from: %v", err)
	}
}

func TestAHostRowMakesAPartyAUnixHopMayNameAndAnUnknownPartyStillFails(t *testing.T) {
	text := "group 1\nservice sentinel 2\nhost room 3\nhop sentinel room unix\nhop room sentinel unix\n"
	tab, err := ParseTable(text)
	if err != nil {
		t.Fatal(err)
	}
	if tab.Services["room"] != 3 || !tab.Hosts["room"] || tab.Hosts["sentinel"] {
		t.Fatalf("services %v hosts %v", tab.Services, tab.Hosts)
	}
	if got := tab.Callers("room"); len(got) != 1 || got[0] != "sentinel" {
		t.Fatalf("room's callers are %v, want [sentinel]", got)
	}
	for text, want := range map[string]string{
		"group 1\nservice sentinel 2\nhop sentinel room unix\n":  "no service row",
		"group 1\nservice sentinel 2\nhost sentinel 3\n":         "already a party",
		"group 1\nhost room nine\n":                              "not a uid",
		"group 1\nhost room\n":                                   "unreadable host row",
		"group 1\nservice a 1\nhop a ghost unix\nhost ghost 2\n": "",
	} {
		_, err := ParseTable(text)
		if want == "" { // the control: the host row after the hop still resolves it
			if err != nil {
				t.Errorf("%q: %v", text, err)
			}
			continue
		}
		if err == nil || !strings.Contains(err.Error(), want) {
			t.Errorf("%q: got %v, want %q", text, err, want)
		}
	}
}

// A group row without a gid is refused like any malformed row; the control is the row with one.
func TestAGroupRowWithoutAGidIsRefused(t *testing.T) {
	good := "group 65532\nservice a 65540\n"
	if tab, err := ParseTable(good); err != nil || tab.Group != 65532 {
		t.Fatalf("the control: %+v %v", tab, err)
	}
	for _, bad := range []string{"group\nservice a 65540\n", "group   # no gid\nservice a 65540\n", "group x\n"} {
		if _, err := ParseTable(bad); err == nil || !strings.Contains(err.Error(), "gid") {
			t.Errorf("%q: %v", bad, err)
		}
	}
}
