//go:build !linux && !darwin

package hops

import (
	"fmt"
	"net"
	"runtime"
)

// PeerUID cannot be answered here, so every peer is refused.
func PeerUID(*net.UnixConn) (uint32, error) {
	return 0, fmt.Errorf("no way to read a unix peer's uid on %s", runtime.GOOS)
}
