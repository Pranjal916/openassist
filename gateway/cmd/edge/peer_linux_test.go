//go:build linux

package main

import (
	"fmt"
	"net"
	"net/http"
	"os"
	"path/filepath"
	"runtime"
	"sync"
	"syscall"
	"testing"
	"time"

	"openassist/gateway/internal/hops"
)

// THE EDGE SERVES THE SENTINEL ALONE, by the kernel's word (SO_PEERCRED) and not the caller's.
//
// This needs root, to present a connection as another uid. Each thread of a Linux process has its
// own credentials, so the dial runs on one locked thread whose real and effective uid are set with the raw
// syscall (the libc-free syscall.Setuid would change every thread). Without root it SKIPS and
// says why; a green run elsewhere proves nothing about this wall, and `go test` on a Mac does
// not run it. The wall is run in a Linux container.
func dialAs(t *testing.T, uid int, sock string) (status int, err error) {
	t.Helper()
	type result struct {
		status int
		err    error
	}
	done := make(chan result, 1)
	go func() {
		runtime.LockOSThread() // never unlocked: the thread ends with this goroutine, uid and all
		if _, _, e := syscall.RawSyscall(syscall.SYS_SETRESUID, uintptr(uid), uintptr(uid), ^uintptr(0)); e != 0 {
			done <- result{0, fmt.Errorf("setresuid(%d): %v", uid, e)}
			return
		}
		// DIALED HERE, on the locked thread: http.Transport would dial from a goroutine of its own.
		conn, e := net.Dial("unix", sock)
		if e != nil {
			done <- result{0, e}
			return
		}
		client := http.Client{Timeout: 3 * time.Second, Transport: &http.Transport{
			DisableKeepAlives: true,
			Dial:              func(_, _ string) (net.Conn, error) { return conn, nil }}}
		resp, e := client.Get("http://edge/healthz")
		if e != nil {
			done <- result{0, e}
			return
		}
		resp.Body.Close()
		done <- result{resp.StatusCode, nil}
	}()
	r := <-done
	return r.status, r.err
}

func TestTheEdgeAdmitsTheSentinelsUidAndRefusesTheAgents(t *testing.T) {
	if os.Getuid() != 0 {
		t.Skip("SKIPPED: this wall presents connections as other uids and needs root (run it in a Linux container)")
	}
	const sentinelUID, agentUID = 65542, 65544
	table, err := hops.ParseTable(fmt.Sprintf(`
group 65532
service sentinel %d
service agent %d
service edge 0
hop sentinel edge unix
hop edge sentinel unix
`, sentinelUID, agentUID))
	if err != nil {
		t.Fatal(err)
	}
	dir, err := os.MkdirTemp("", "edge-peer")
	if err != nil {
		t.Fatal(err)
	}
	defer os.RemoveAll(dir)
	if err := os.Chmod(dir, 0o755); err != nil {
		t.Fatal(err)
	}
	ln, err := hops.Listen(dir, "edge", table, guardLogf(t))
	if err != nil {
		t.Fatal(err)
	}
	e := &edge{}
	srv := &http.Server{Handler: e.handler(), ConnContext: hops.ConnContext}
	go srv.Serve(ln)
	defer srv.Close()
	sock := filepath.Join(dir, "edge", "edge.sock")

	if status, err := dialAs(t, sentinelUID, sock); err != nil || status != http.StatusOK {
		t.Fatalf("control, the sentinel's uid: status %d, err %v", status, err)
	}
	if status, err := dialAs(t, agentUID, sock); err == nil {
		t.Fatalf("the agent's uid was answered (HTTP %d); the edge must close it unread", status)
	}
	if status, err := dialAs(t, 4242, sock); err == nil {
		t.Fatalf("an uid the table does not list was answered (HTTP %d)", status)
	}
}

// guardLogf returns a Logf that drops lines once the test is over, so a goroutine still
// running at that point cannot call t.Logf after the test has returned.
func guardLogf(t *testing.T) func(string, ...any) {
	var mu sync.Mutex
	closed := false
	t.Cleanup(func() { mu.Lock(); closed = true; mu.Unlock() })
	return func(format string, args ...any) {
		mu.Lock()
		defer mu.Unlock()
		if !closed {
			t.Logf(format, args...)
		}
	}
}
