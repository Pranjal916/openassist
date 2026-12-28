package broker

import (
	"context"
	"net"
	"strings"
	"sync/atomic"
	"testing"
)

// DialPinned connects over TCP only: a unix socket path is not a destination, so the hop
// sockets and every other local socket are out of reach by construction. The control is a TCP
// dial to a public address, which reaches the connect step.
func TestDialPinnedDialsTCPOnlyAndChecksTheAddressBeforeConnecting(t *testing.T) {
	var connects atomic.Int32
	o := DialOptions{Connect: func(context.Context, string, string) (net.Conn, error) {
		connects.Add(1)
		c, _ := net.Pipe()
		return c, nil
	}}
	for _, network := range []string{"unix", "unixgram", "ip4:icmp", ""} {
		if _, err := DialPinned(context.Background(), network, "/run/hops/sentinel/sentinel.sock:443", o); err == nil ||
			!strings.Contains(err.Error(), "TCP only") {
			t.Errorf("network %q: %v, want a refusal naming TCP", network, err)
		}
	}
	if _, err := DialPinned(context.Background(), "tcp", "127.0.0.1:443", o); err == nil {
		t.Error("a loopback literal was dialled")
	}
	if connects.Load() != 0 {
		t.Fatalf("the connect step ran %d times for refused destinations", connects.Load())
	}
	c, err := DialPinned(context.Background(), "tcp", "93.184.216.34:443", o)
	if err != nil {
		t.Fatalf("control, a public address: %v", err)
	}
	c.Close()
	if connects.Load() != 1 {
		t.Fatalf("control: %d connects", connects.Load())
	}
}
