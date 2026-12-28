package egress

import (
	"fmt"
	"net"
	"os"
	"regexp"
	"strings"
)

// nameRE is a DNS name: lower-case labels of letters, digits and hyphens (none starting or ending
// with one), two or more of them.
var nameRE = regexp.MustCompile(`^([a-z0-9]([a-z0-9-]*[a-z0-9])?\.)+[a-z0-9]([a-z0-9-]*[a-z0-9])?$`)

// ValidName reports whether host is a lower-case DNS name of two or more labels, at most 253 bytes:
// not an address, a socket path, a wildcard or a name with a port or a trailing dot. A destination
// that fails it is never resolved.
func ValidName(host string) bool {
	return len(host) <= 253 && net.ParseIP(host) == nil && nameRE.MatchString(host)
}

// JourneyPrivateHostEnv names the hosts, if any, that a caller may admit past
// `ForbiddenAddress`'s private-range refusal: a comma-separated list of exact host names.
//
// THE JOURNEY NEEDS A REAL FETCH OF A REAL PAGE, and every page it can serve itself resolves
// inside this compose network — which `ForbiddenAddress` exists to refuse for anyone else.
// Widening the check generally would be widening it for the product; naming hosts here
// widens it for nothing the owner runs, because this variable is set only in the journey's
// own compose override and `deploy/journey.py`'s wall greps the product's compose file for
// it and fails if it is ever there. Two names, because the journey's search host must be
// allowlisted and the page it points at must not: one stub, two network aliases.
//
// READ AT THE DIAL, NOT INSIDE THIS FUNCTION. `ForbiddenAddress` decides an address and knows
// no host names; the caller that resolved one (`broker.dialChecked`) is where a private
// answer for THESE HOSTS, and no other reason, is let through — keeping the exception one
// `if` at one call site rather than a parameter every caller of this function must now thread.
const JourneyPrivateHostEnv = "OPENASSIST_JOURNEY_PRIVATE_HOST"

// JourneyPrivateHost is the current value of JourneyPrivateHostEnv, or "" when unset — which
// is every install but the journey's own.
func JourneyPrivateHost() string {
	return strings.TrimSpace(os.Getenv(JourneyPrivateHostEnv))
}

// JourneyAdmits reports whether `host` is one of the names JourneyPrivateHostEnv lists.
// Exact, case-insensitive matches only: a suffix or a pattern here would be a wildcard for
// private addresses.
func JourneyAdmits(host string) bool {
	host = strings.ToLower(strings.TrimSpace(host))
	if host == "" {
		return false
	}
	for _, name := range strings.Split(JourneyPrivateHost(), ",") {
		if strings.ToLower(strings.TrimSpace(name)) == host {
			return true
		}
	}
	return false
}

// ForbiddenAddress reports why this gateway will not connect to an address, or nil.
//
// AN ALLOWLIST OF NAMES IS NOT AN ALLOWLIST OF PLACES. `egress_allowlist` admits a HOST, and
// a host is whatever DNS says it is at the moment of the call — so an allowlisted name
// resolving to 127.0.0.1 reaches this machine's own loopback services, to 169.254.169.254
// reaches a cloud metadata endpoint, and to 10.0.0.1 reaches whatever is on the owner's LAN.
// None of those is the host the rule admitted, and the rule cannot see the difference: it is
// checked against a string before the name is resolved.
//
// So the DIAL is checked, not just the name, and it is checked against the address that will
// actually be connected to rather than against a resolution made earlier and trusted since.
// That closes the rebind as well as the redirect: an answer that is public on the first
// lookup and private on the second is refused on the second.
//
// EVERY FORM OF EACH RANGE, because the point of the list is that a spelling is not a
// defence. An IPv4-mapped IPv6 address (`::ffff:127.0.0.1`) is the loopback wearing a longer
// name, and `net.IP` compares as sixteen bytes — so the mapped form is unwrapped first and
// every check below sees one address in one shape.
//
// THIS FUNCTION KNOWS NO HOST NAMES, on purpose: it decides an ADDRESS, and every caller in
// this build already has one shared home for the one exception a caller may make — the
// journey's switch, `JourneyPrivateHost` below — asked at the DIAL, not here, so a private
// address is still refused by this function for anyone who does not ask.
func ForbiddenAddress(ip net.IP) error {
	if ip == nil {
		return fmt.Errorf("this gateway will not connect to an address it cannot read")
	}
	// THE MAPPED FORM IS THE SAME PLACE. `To4` returns the four bytes for a v4 address and
	// for a v4-in-v6 one, and nil for a real v6 address — which is exactly the unwrapping
	// this needs, because every v4 rule below would otherwise miss `::ffff:10.0.0.1`.
	if v4 := ip.To4(); v4 != nil {
		ip = v4
	} else if inner := embeddedV4(ip); inner != nil && !ip.IsLoopback() && !ip.IsUnspecified() {
		// NAT64, 6to4 and IPv4-compatible forms carry an IPv4 address that a relay would connect
		// to: the metadata address wears 64:ff9b::a9fe:a9fe, loopback wears 2002:7f00:1::1.
		if err := ForbiddenAddress(inner); err != nil {
			return refuse(ip, "an IPv6 form of "+inner.String()+", which is refused")
		}
	} else if siteLocal.Contains(ip) {
		return refuse(ip, "site-local (fec0::/10), the retired private range")
	}

	switch {
	case ip.IsUnspecified():
		// 0.0.0.0 and :: mean "this host" to connect(2) on most platforms.
		return refuse(ip, "the unspecified address, which connects to this machine")
	case ip.IsLoopback():
		return refuse(ip, "loopback, which is this machine's own services")
	case ip.IsMulticast(), ip.IsInterfaceLocalMulticast():
		// ASKED BEFORE LINK-LOCAL, because the link-local multicast groups are a SUBSET of
		// multicast and answering "link-local" for 224.0.0.1 names the narrower fact. The
		// refusal is the same either way; the sentence is what a person reads.
		return refuse(ip, "multicast, which is not one destination")
	case ip.IsLinkLocalUnicast():
		// 169.254.0.0/16 and fe80::/10. The cloud metadata endpoint lives here, and it is
		// the single most valuable address a request can be talked into reaching.
		return refuse(ip, "link-local, where a host's own metadata service lives")
	case ip.IsPrivate():
		// 10/8, 172.16/12, 192.168/16, and fc00::/7 for v6.
		return refuse(ip, "a private range, which is the owner's own network")
	case ip.To4() != nil && (ip[0] == 0 || ip[0] >= 240):
		// 0.0.0.0/8 is "this network" and 240.0.0.0/4 is reserved, the broadcast address among it.
		return refuse(ip, "a reserved IPv4 block (0.0.0.0/8 or 240.0.0.0/4)")
	case cgnat.Contains(ip):
		// 100.64.0.0/10. Carrier-grade NAT, and the range a mesh VPN hands out here — so it
		// is other machines the owner can reach and this gateway was never pointed at.
		return refuse(ip, "carrier-grade NAT, which reaches machines on the owner's mesh")
	}
	return nil
}

// privateLastLabels are the final labels no public resolver answers for: this machine, its network, reverse lookups. The same list as the
// rooms' (`core/workload/egress.py` `_PRIVATE_TLDS`).
var privateLastLabels = map[string]bool{"localhost": true, "local": true, "internal": true, "lan": true, "localdomain": true, "arpa": true}

// PrivateHost reports whether host names a place only this machine or its network answers: an address literal `ForbiddenAddress` refuses,
// a one-label name, or a name ending in a label no public resolver answers for. It reads the name and is no substitute for the dial's
// check of the address actually connected to; it lets a refusal come before a connection, for a host that can never be public.
//
// A HOST WHOSE LAST LABEL IS A NUMBER is an address however it is spelt: a URL parser (WHATWG, as Node's) and inet_aton read
// `0xa9.0xfe.0xa9.0xfe`, `0251.0376.0251.0376`, `0x7f.1` and `127.1` as IPv4 (NumericIPv4), and one they cannot read is invalid, never a
// DNS name. It is true for every such host, as the Python twin's `NUMBER` rule refuses it (`core/workload/egress.py`): no public name ends in
// a number, and the reason a caller writes names the address the spelling decodes to.
func PrivateHost(host string) bool {
	host = strings.TrimSuffix(strings.ToLower(strings.TrimSpace(host)), ".")
	if host == "" {
		return true
	}
	if ip := net.ParseIP(strings.Trim(host, "[]")); ip != nil {
		return ForbiddenAddress(ip) != nil
	}
	labels := strings.Split(host, ".")
	last := labels[len(labels)-1]
	return len(labels) == 1 || privateLastLabels[last] || numberLabel.MatchString(last)
}

// numberLabel is a label a URL parser reads as a number: digits (decimal, or octal with a leading 0), or `0x` and hex digits. The Python
// twin's `NUMBER`.
var numberLabel = regexp.MustCompile(`^(?:[0-9]+|0x[0-9a-f]*)$`)

// NumericIPv4 is the IPv4 address a host spelt in numbers stands for, as inet_aton and the WHATWG URL parser read it: one to four parts
// split on dots, each decimal, octal (a leading 0) or hex (`0x`), the last filling every byte the earlier ones leave. `127.1` is 127.0.0.1,
// `0x7f000001` is too, `0251.0376.0251.0376` is 169.254.169.254. ok is false for a host that is not all numbers or does not fit.
func NumericIPv4(host string) (ip net.IP, ok bool) {
	host = strings.TrimSuffix(strings.ToLower(strings.TrimSpace(host)), ".")
	parts := strings.Split(host, ".")
	if host == "" || len(parts) > 4 {
		return nil, false
	}
	nums := make([]uint64, len(parts))
	for i, part := range parts {
		n, ok := ipv4Part(part)
		if !ok || (i < len(parts)-1 && n > 255) {
			return nil, false
		}
		nums[i] = n
	}
	last := nums[len(nums)-1]
	if last >= 1<<(8*(5-len(nums))) {
		return nil, false
	}
	value := last
	for i, n := range nums[:len(nums)-1] {
		value += n << (8 * (3 - i))
	}
	return net.IPv4(byte(value>>24), byte(value>>16), byte(value>>8), byte(value)), true
}

// ipv4Part is one part of a numeric host: `0x` and hex digits (no digits is 0), a leading 0 and octal digits, or decimal digits.
func ipv4Part(part string) (uint64, bool) {
	base, digits := uint64(10), part
	switch {
	case strings.HasPrefix(part, "0x"):
		base, digits = 16, part[2:]
		if digits == "" {
			return 0, true
		}
	case len(part) > 1 && part[0] == '0':
		base, digits = 8, part[1:]
	case part == "":
		return 0, false
	}
	var n uint64
	for _, c := range digits {
		d := uint64(36)
		switch {
		case c >= '0' && c <= '9':
			d = uint64(c - '0')
		case c >= 'a' && c <= 'f':
			d = uint64(c-'a') + 10
		}
		if d >= base || n > (1<<32) {
			return 0, false
		}
		n = n*base + d
	}
	return n, true
}

// siteLocal is fec0::/10.
var siteLocal = &net.IPNet{IP: net.ParseIP("fec0::"), Mask: net.CIDRMask(10, 128)}

// embeddedV4 is the IPv4 address inside a NAT64 (64:ff9b::/96), 6to4 (2002::/16) or IPv4-compatible
// (::/96) IPv6 address, or nil.
func embeddedV4(ip net.IP) net.IP {
	ip = ip.To16()
	if ip == nil {
		return nil
	}
	zero := func(b []byte) bool {
		for _, c := range b {
			if c != 0 {
				return false
			}
		}
		return true
	}
	switch {
	case ip[0] == 0x00 && ip[1] == 0x64 && ip[2] == 0xff && ip[3] == 0x9b && zero(ip[4:12]):
		return net.IPv4(ip[12], ip[13], ip[14], ip[15])
	case ip[0] == 0x20 && ip[1] == 0x02:
		return net.IPv4(ip[2], ip[3], ip[4], ip[5])
	case zero(ip[:12]) && !zero(ip[12:]):
		return net.IPv4(ip[12], ip[13], ip[14], ip[15])
	}
	return nil
}

// cgnat is 100.64.0.0/10, which `net.IP` has no predicate for.
var cgnat = &net.IPNet{IP: net.IPv4(100, 64, 0, 0), Mask: net.CIDRMask(10, 32)}

func refuse(ip net.IP, why string) error {
	return fmt.Errorf("this gateway will not connect to %s: it is %s. The egress allowlist "+
		"admits a NAME, and a name resolving here is not the host it admitted", ip, why)
}
