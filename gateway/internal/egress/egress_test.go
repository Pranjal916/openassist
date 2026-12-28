package egress

import (
	"net"
	"testing"
)

func TestExtractHost(t *testing.T) {
	cases := []struct {
		name      string
		input     map[string]any
		wantHost  string
		wantFound bool
	}{
		{"url key, full https URL", map[string]any{"url": "https://api.anthropic.com/v1"}, "api.anthropic.com", true},
		{"URL key (uppercase)", map[string]any{"URL": "https://api.anthropic.com/v1"}, "api.anthropic.com", true},
		{"host key, bare host", map[string]any{"host": "example.com"}, "example.com", true},
		{"url with port", map[string]any{"url": "https://example.com:8443/path"}, "example.com", true},
		{"bare host with port, no scheme", map[string]any{"host": "example.com:9090"}, "example.com", true},
		{"mixed case host", map[string]any{"host": "EXAMPLE.Com"}, "example.com", true},
		{"missing keys entirely", map[string]any{"other": "thing"}, "", false},
		{"non-string url value", map[string]any{"url": 12345}, "", false},
		{"non-string host value", map[string]any{"host": map[string]any{"nested": true}}, "", false},
		{"empty string value skipped", map[string]any{"url": ""}, "", false},
		{"malformed url yields no host, not a mis-extracted fragment", map[string]any{"url": "http://[::1"}, "", false},
		{"malformed url with scheme separator only", map[string]any{"url": ":::garbage:::"}, "", false},
		{"prefers url over host when both present", map[string]any{"url": "https://first.example.com", "host": "second.example.com"}, "first.example.com", true},
		{"nil input map", map[string]any(nil), "", false},
	}

	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			host, found := ExtractHost(tc.input)
			if found != tc.wantFound {
				t.Fatalf("found = %v, want %v (host=%q)", found, tc.wantFound, host)
			}
			if found && host != tc.wantHost {
				t.Errorf("host = %q, want %q", host, tc.wantHost)
			}
		})
	}
}

func TestHostAllowed(t *testing.T) {
	allowlist := []string{"api.anthropic.com", ".github.com"}

	cases := []struct {
		name string
		host string
		want bool
	}{
		{"exact match", "api.anthropic.com", true},
		{"exact match is case-insensitive", "API.ANTHROPIC.COM", true},
		{"suffix match", "gist.github.com", true},
		{"suffix match, deeper subdomain", "raw.gist.github.com", true},
		{"suffix pattern does not match bare domain", "github.com", false},
		{"unrelated host denied", "evil.example.com", false},
		{"host with port still matches after stripping", "api.anthropic.com:443", true},
		{"substring but not suffix does not match", "notgithub.com", false},
	}

	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			got := HostAllowed(tc.host, allowlist)
			if got != tc.want {
				t.Errorf("HostAllowed(%q, %v) = %v, want %v", tc.host, allowlist, got, tc.want)
			}
		})
	}
}

func TestHostAllowed_EmptyAllowlistDeniesEverything(t *testing.T) {
	cases := []string{"api.anthropic.com", "localhost", "", "evil.com"}
	for _, host := range cases {
		if HostAllowed(host, []string{}) {
			t.Errorf("HostAllowed(%q, []) = true, want false (empty allowlist must deny everything)", host)
		}
		if HostAllowed(host, nil) {
			t.Errorf("HostAllowed(%q, nil) = true, want false (nil allowlist must deny everything)", host)
		}
	}
}

func TestStripPort(t *testing.T) {
	cases := []struct{ in, want string }{
		{"example.com", "example.com"},
		{"example.com:8080", "example.com"},
		{"[::1]", "[::1]"},
		{"[::1]:8080", "[::1]"},
		{"", ""},
	}
	for _, tc := range cases {
		if got := stripPort(tc.in); got != tc.want {
			t.Errorf("stripPort(%q) = %q, want %q", tc.in, got, tc.want)
		}
	}
}

// TestCarriesContent is the direction half's input: whether a call would SEND a payload or
// only ask for one. The list of keys cannot be complete — a third-party tool names its
// payload whatever it likes, and the CVE lookup builds its OSV body below the gateway
// entirely — and the honest test is that the shapes it does know are read correctly and
// that an empty one is not a payload.
func TestCarriesContent(t *testing.T) {
	cases := []struct {
		name  string
		input map[string]any
		want  bool
		key   string
	}{
		{"a prompt is content", map[string]any{"url": "https://x", "prompt": "notes"}, true, "prompt"},
		{"a body is content", map[string]any{"body": "notes"}, true, "body"},
		{"a json object is content", map[string]any{"json": map[string]any{"a": 1}}, true, "json"},
		{"a list payload is content", map[string]any{"data": []any{"a"}}, true, "data"},
		{"a url alone is not", map[string]any{"url": "https://x"}, false, ""},
		{"an empty string is not", map[string]any{"body": ""}, false, ""},
		{"whitespace is not", map[string]any{"prompt": "   "}, false, ""},
		{"an empty object is not", map[string]any{"json": map[string]any{}}, false, ""},
		{"an empty list is not", map[string]any{"data": []any{}}, false, ""},
		{"nil is not", map[string]any{"body": nil}, false, ""},
		// THE WRITTEN LIMIT, AS A CASE. The CVE lookup declares a url, a host and a purpose
		// string; its actual OSV query is assembled after this decision and never reaches
		// here. Naming it in a test is how the limit stays visible.
		{"a field this list does not know is invisible",
			map[string]any{"url": "https://api.osv.dev/v1/querybatch", "purpose": "CVE lookup"}, false, ""},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			key, got := CarriesContent(tc.input)
			if got != tc.want || key != tc.key {
				t.Errorf("CarriesContent = (%q, %v), want (%q, %v)", key, got, tc.key, tc.want)
			}
		})
	}
}

// Addresses that are another address in a longer spelling, and the reserved blocks, are refused.
// Each public control is dialled by the same function and passes.
func TestEmbeddedAndReservedAddressesAreForbidden(t *testing.T) {
	for _, a := range []string{"64:ff9b::a9fe:a9fe", "64:ff9b::7f00:1", "64:ff9b::a00:1", "2002:7f00:1::1", "2002:a9fe:a9fe::1",
		"2002:c0a8:101::", "::127.0.0.1", "::10.0.0.1", "::169.254.169.254", "fec0::1", "feff::1", "0.1.2.3", "0.0.0.1",
		"240.0.0.1", "255.255.255.255", "250.1.2.3"} {
		if ForbiddenAddress(net.ParseIP(a)) == nil {
			t.Errorf("%s was allowed", a)
		}
	}
	for _, a := range []string{"93.184.216.34", "8.8.8.8", "2606:4700:4700::1111", "64:ff9b::5db8:d822", "2002:5db8:d822::1", "1.1.1.1"} {
		if err := ForbiddenAddress(net.ParseIP(a)); err != nil {
			t.Errorf("control %s: %v", a, err)
		}
	}
}

// The LAN exception (docs/specs/plugins.md). A room may be allowed one pinned LAN address in its OWN proxy, and this function is not that
// proxy: it is the dial check of the sentinel's fetch, the edge and the broker, which serve web_fetch, search and the registry reads. Every
// class of address a `lan` entry may name (10/8, 172.16/12, 192.168/16, fc00::/7 and the mesh VPN's 100.64/10), at its first, a middle and
// its last address, stays refused here, and so does a home name: the exception is rendered into one room's proxy config and into no input
// of this package, which has none for it.
func TestEveryAddressClassALanEntryMayNameIsStillForbidden(t *testing.T) {
	for _, a := range []string{
		"10.0.0.0", "10.0.0.5", "10.128.4.4", "10.255.255.254", "172.16.0.1", "172.20.1.1", "172.31.255.254", "192.168.0.1", "10.123.0.10",
		"192.168.255.254", "fc00::1", "fd00::1", "fdaa:bbcc::10", "fdff:ffff:ffff:ffff:ffff:ffff:ffff:fffe", "100.64.0.1", "100.100.100.100",
		"100.127.255.254", "::ffff:10.123.0.10", "::ffff:100.64.0.1",
	} {
		if ForbiddenAddress(net.ParseIP(a)) == nil {
			t.Errorf("%s, an address a lan entry may name, was allowed to the sentinel's, the edge's and the broker's dial", a)
		}
	}
	for _, name := range []string{"node1.home.arpa", "printer.local", "nas.lan", "wiki", "status.internal"} {
		if !PrivateHost(name) {
			t.Errorf("%s, a name a lan entry may carry, is not private to this package's reading", name)
		}
	}
}

// A host spelt in numbers is an address to a URL parser and to inet_aton, so the sentinel's early refusal reads it as one. Every spelling
// of metadata, loopback and a LAN address below passed as "a public host" before; each now decodes to the address it names and is private.
func TestEveryNumericSpellingOfAnIPv4AddressIsReadAsThatAddress(t *testing.T) {
	for host, want := range map[string]string{
		"0xa9.0xfe.0xa9.0xfe": "169.254.169.254", "0251.0376.0251.0376": "169.254.169.254", "0xa9fea9fe": "169.254.169.254",
		"2852039166": "169.254.169.254", "0251.0xfe.43518": "169.254.169.254", "0xA9.254.0251.0XFE": "169.254.169.254",
		"0x7f.0.0.1": "127.0.0.1", "0177.0.0.1": "127.0.0.1", "127.1": "127.0.0.1", "0x7f.1": "127.0.0.1", "0x7f000001": "127.0.0.1",
		"017700000001": "127.0.0.1", "127.0.1": "127.0.0.1", "0x.0.0.0": "0.0.0.0", "10.0.0.0x1": "10.0.0.1", "10.1": "10.0.0.1",
		"012.0.0.1": "10.0.0.1", "0xc0.0xa8.0x1.0x1": "192.168.1.1", "100.64.1": "100.64.0.1", "127.0.0.1.": "127.0.0.1",
	} {
		ip, ok := NumericIPv4(host)
		if !ok || ip.String() != want {
			t.Errorf("%s decodes to %v (%v), want %s", host, ip, ok, want)
		}
		if !PrivateHost(host) {
			t.Errorf("%s, which is %s, is not private to PrivateHost", host, want)
		}
	}
	// A public address spelt as numbers is still no name: the Python twin's NUMBER rule refuses it, and so does this.
	for _, host := range []string{"0x08.0x08.0x08.0x08", "134744072", "1.2.3.4.5", "999.1.1.1", "0x1ffffffff", "08.1.1.1", "1.0x"} {
		if !PrivateHost(host) {
			t.Errorf("%s ends in a number, which no public name does", host)
		}
	}
	for _, host := range []string{"1.2.3.4.5", "999.1.1.1", "0x1ffffffff", "08.1.1.1", "256.256", "1..1", "example.com", "0xz.1"} {
		if ip, ok := NumericIPv4(host); ok {
			t.Errorf("%s is no IPv4 spelling, and decoded to %s", host, ip)
		}
	}
	// Controls: names with digits in them are names.
	for _, host := range []string{"pypi.org", "1password.com", "0x0.st", "api.123.example", "a1.b2.co"} {
		if PrivateHost(host) {
			t.Errorf("control %s is a public name, read as private", host)
		}
	}
}
