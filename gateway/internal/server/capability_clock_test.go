package server

import (
	"sync"
	"testing"
	"time"
)

// capabilityClock is the fake clock a test installs on the gateway's capability store: time stands
// still until Advance moves it, so a lifetime or a grace is crossed on purpose, never by how fast the
// machine runs. The grace /turns/end opens (turnGrace) is read off the same clock.
type capabilityClock struct {
	mu  sync.Mutex
	now time.Time
}

func fakeCapabilityClock(t *testing.T, srv *gatewayServer) *capabilityClock {
	t.Helper()
	c := &capabilityClock{now: time.Now()}
	srv.capabilities.SetClock(c.Now)
	// A nil clock would panic the store; the real one is time.Now, which is what NewStore installs.
	t.Cleanup(func() { srv.capabilities.SetClock(time.Now) })
	return c
}

func (c *capabilityClock) Now() time.Time {
	c.mu.Lock()
	defer c.mu.Unlock()
	return c.now
}

func (c *capabilityClock) Advance(d time.Duration) {
	c.mu.Lock()
	defer c.mu.Unlock()
	c.now = c.now.Add(d)
}
