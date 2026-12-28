//go:build darwin

package hops

import (
	"encoding/binary"
	"fmt"
	"net"
	"syscall"
	"unsafe"
)

// PeerUID is the uid of the process on the other end of a unix connection. macOS answers
// LOCAL_PEERCRED with a struct xucred (version, uid, ...); this exists so the suite runs on a
// developer's Mac, and the product's hops run on Linux.
func PeerUID(c *net.UnixConn) (uint32, error) {
	raw, err := c.SyscallConn()
	if err != nil {
		return 0, err
	}
	var buf [76]byte
	var errno syscall.Errno
	if err := raw.Control(func(fd uintptr) {
		size := uint32(len(buf))
		const solLocal, localPeercred = 0, 1
		_, _, errno = syscall.Syscall6(syscall.SYS_GETSOCKOPT, fd, solLocal, localPeercred,
			uintptr(unsafe.Pointer(&buf[0])), uintptr(unsafe.Pointer(&size)), 0)
	}); err != nil {
		return 0, err
	}
	if errno != 0 {
		return 0, fmt.Errorf("LOCAL_PEERCRED: %w", errno)
	}
	return binary.NativeEndian.Uint32(buf[4:8]), nil
}
