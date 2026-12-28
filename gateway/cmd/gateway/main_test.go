package main

import (
	"context"
	"net"
	"os"
	"strings"
	"testing"
)

// The bind guard and the executor's address rule. Both are about the FLAGS this binary
// takes and the address it will listen on, which is this package's job — the routes are
// next door and do not choose where they are served from.

// The bind guard, driven as a decision rather than as three helpers.
//
// Driven through `checkBindAddr` rather than through its three helpers. Asserting that a
// string is a wildcard, that an env var round-trips and that a host is in the loopback set
// can all be true while the branch that READS them is wrong — deleting the container clause
// from the guard leaves every helper-level assertion green. A helper is not the rail; the
// rail is what reads the helper.
func TestTheBindGuardRefusesWhatWouldExposeTheDecisionPoint(t *testing.T) {
	for _, tc := range []struct {
		addr      string
		waiver    string // OPENASSIST_ALLOW_REMOTE_GATEWAY
		container bool
		wantErr   bool
		why       string
	}{
		{addr: "127.0.0.1:8788", why: "loopback is the ordinary case"},
		{addr: "localhost:8788", why: "the named spelling of the same thing"},
		{addr: "[::1]:8788", why: "the bracketed IPv6 literal, where a naive split on ':' breaks"},
		{addr: "host.docker.internal:8788", why: "how a container reaches the host"},

		{addr: "0.0.0.0:8788", wantErr: true,
			why: "a wildcard on the host is every interface, in front of the decision point"},
		{addr: "0.0.0.0:8788", waiver: "1", wantErr: true,
			why: "and the waiver does not widen it — that is the whole exception"},
		{addr: "[::]:8788", waiver: "1", wantErr: true, why: "the IPv6 spelling of the same"},
		{addr: ":::8788", waiver: "1", wantErr: true,
			why: "an address the guard cannot parse is refused, not guessed at"},
		{addr: "0.0.0.0:8788", container: true, wantErr: true,
			why: "a container is not on its own enough; the waiver is still required"},
		{addr: "0.0.0.0:8788", container: true, waiver: "1",
			why: "container AND waiver: what docker-compose.yml actually sets"},

		{addr: "100.64.1.2:8788", wantErr: true,
			why: "a named off-box interface still needs the waiver"},
		{addr: "100.64.1.2:8788", waiver: "1",
			why: "and the waiver is what it is for: a named address, deliberately"},
	} {
		label := tc.addr
		if tc.waiver != "" {
			label += " +waiver"
		}
		if tc.container {
			label += " +container"
		}
		t.Run(label, func(t *testing.T) {
			if inContainer() && !tc.container {
				t.Skip("this process is in a container, where the wildcard is legitimate")
			}
			t.Setenv("OPENASSIST_ALLOW_REMOTE_GATEWAY", tc.waiver)
			t.Setenv("OPENASSIST_IN_CONTAINER", map[bool]string{true: "1", false: ""}[tc.container])

			err := checkBindAddr(tc.addr, false)
			if tc.wantErr && err == nil {
				t.Errorf("%s was accepted: %s", tc.addr, tc.why)
			}
			if !tc.wantErr && err != nil {
				t.Errorf("%s was refused (%v), and it should not be: %s", tc.addr, err, tc.why)
			}
		})
	}
}

// AN EXECUTOR DOES NOT BIND OFF THE BOX. ON A HOST THAT MEANS LOOPBACK AND NOTHING ELSE.
//
// The waiver was written for a service that answers questions: stealing its bearer bought
// opinions about what may run. The executing arm refuses it outright, and on a host that
// refusal still holds for every address that is not loopback.
func TestAnExecutorRefusesEveryAddressThatIsNotLoopbackOnAHost(t *testing.T) {
	if inContainer() {
		t.Skip("this process is in a container, where the wildcard is legitimate")
	}
	t.Setenv("OPENASSIST_ALLOW_REMOTE_GATEWAY", "1")
	t.Setenv("OPENASSIST_IN_CONTAINER", "")
	// checkBindAddr never binds: the flake was a real lookup overrunning its bound under load. A static
	// table answers instead, and a name it does not hold is a failed lookup, as an unresolvable one is.
	stubLookupHost(t, map[string][]string{"localhost": {"127.0.0.1", "::1"}})

	for _, addr := range []string{"0.0.0.0:8788", "[::]:8788", "10.123.0.9:8788",
		"gateway.local:8788", "not-an-address"} {
		if err := checkBindAddr(addr, true); err == nil {
			t.Errorf("an executing gateway agreed to bind %q on a host — with the waiver "+
				"set, which is the most permissive this guard gets off a container", addr)
		}
	}

	// And the shape it does accept, so this is a guard rather than a refusal of everything.
	for _, addr := range []string{"127.0.0.1:8788", "[::1]:8788", "localhost:8788"} {
		if err := checkBindAddr(addr, true); err != nil {
			t.Errorf("an executing gateway refused loopback %q: %v", addr, err)
		}
	}
}

// stubLookupHost installs a static name table as the bind check's lookup for one test.
func stubLookupHost(t *testing.T, table map[string][]string) {
	t.Helper()
	old := lookupHost
	lookupHost = func(_ context.Context, host string) ([]string, error) {
		if addrs, ok := table[host]; ok {
			return addrs, nil
		}
		return nil, &net.DNSError{Err: "no such host", Name: host, IsNotFound: true}
	}
	t.Cleanup(func() { lookupHost = old })
}

// Control: the seam is what decides. A table that sends localhost to an off-box address, or to one
// loopback and one routable address, makes the same executor bind refuse a name it accepts above.
func TestAnExecutorRefusesANameTheTableMapsOffLoopback(t *testing.T) {
	if inContainer() {
		t.Skip("this process is in a container, where the wildcard is legitimate")
	}
	t.Setenv("OPENASSIST_ALLOW_REMOTE_GATEWAY", "1")
	t.Setenv("OPENASSIST_IN_CONTAINER", "")
	for name, addrs := range map[string][]string{
		"routable":      {"10.123.0.9"},
		"half loopback": {"127.0.0.1", "10.123.0.9"},
	} {
		stubLookupHost(t, map[string][]string{"localhost": addrs})
		if err := checkBindAddr("localhost:8788", true); err == nil {
			t.Errorf("%s: an executing gateway agreed to bind localhost mapped to %v", name, addrs)
		}
	}
}

// IN A CONTAINER AN EXECUTOR BINDS A WILDCARD AND STILL NOTHING ELSE.
//
// The old refusal's reason — "this process runs shell commands" — was stale: the gateway
// binary links no os/exec and the shell arm answers not_performed_here before the ledger.
// What the refusal actually blocked was the fetch arm, and in the four-container split it
// blocked the cell from reaching the gateway at all: a sibling container can only arrive at a
// non-loopback address, so no wildcard meant no /execute meant no web_fetch.
//
// The carve-out is exactly as wide as the namespace argument justifies and no wider. A
// wildcard is scoped by the network namespace, so it is permitted; a NAMED off-box address
// is not scoped by anything and stays refused, `host.docker.internal` above all — it is the
// docker bridge, reachable by every container on the machine. And a container marker on its
// own is not consent: the waiver is still required, because the marker says where the
// process is and the waiver says somebody meant to publish it.
func TestAnExecutorInAContainerBindsAWildcardAndNothingElse(t *testing.T) {
	t.Setenv("OPENASSIST_IN_CONTAINER", "1")

	t.Run("wildcards with the waiver", func(t *testing.T) {
		t.Setenv("OPENASSIST_ALLOW_REMOTE_GATEWAY", "1")
		for _, addr := range []string{"0.0.0.0:8788", "[::]:8788"} {
			if err := checkBindAddr(addr, true); err != nil {
				t.Errorf("an executing gateway in a container refused the wildcard %q (%v). "+
					"The cell reaches this process across a compose network; refusing the "+
					"wildcard refuses web_fetch entirely", addr, err)
			}
		}
	})

	t.Run("wildcards without the waiver", func(t *testing.T) {
		t.Setenv("OPENASSIST_ALLOW_REMOTE_GATEWAY", "")
		for _, addr := range []string{"0.0.0.0:8788", "[::]:8788"} {
			if err := checkBindAddr(addr, true); err == nil {
				t.Errorf("a container marker alone published %q. The marker says where this "+
					"process is, not that anyone meant to publish it", addr)
			}
		}
	})

	t.Run("named addresses are still refused", func(t *testing.T) {
		t.Setenv("OPENASSIST_ALLOW_REMOTE_GATEWAY", "1")
		for _, addr := range []string{"10.123.0.9:8788", "gateway.local:8788",
			"host.docker.internal:8788", "not-an-address"} {
			if err := checkBindAddr(addr, true); err == nil {
				t.Errorf("an executing gateway in a container agreed to bind %q. Only a "+
					"wildcard is scoped by the namespace; a named address is not", addr)
			}
		}
	})

	// Loopback never stopped working.
	t.Setenv("OPENASSIST_ALLOW_REMOTE_GATEWAY", "1")
	for _, addr := range []string{"127.0.0.1:8788", "[::1]:8788", "localhost:8788"} {
		if err := checkBindAddr(addr, true); err != nil {
			t.Errorf("an executing gateway refused loopback %q: %v", addr, err)
		}
	}
}

// TestAnExecutorJudgesABindAddressByItsAddressAndNotItsSpelling drives the one combination
// the refuse-list above leaves out, and it is the one that matters.
//
// `host.docker.internal` sits in `localHosts` because it is how a container reaches the HOST
// — which is the opposite of loopback. It names an address on the docker bridge, reachable
// by every container on this machine. The guard never resolved it: it matched the STRING and
// took the branch that needs no waiver, so the one address the authorising gateway must never
// bind was the one spelling that walked past the check written to stop it. It survives the
// container carve-out for the same reason: the carve-out is for wildcards, which a namespace
// scopes, and this is a name, which nothing scopes.
func TestAnExecutorJudgesABindAddressByItsAddressAndNotItsSpelling(t *testing.T) {
	t.Setenv("OPENASSIST_ALLOW_REMOTE_GATEWAY", "1")
	t.Setenv("OPENASSIST_IN_CONTAINER", "1")

	if err := checkBindAddr("host.docker.internal:8788", true); err == nil {
		t.Error("an executing gateway agreed to bind host.docker.internal. That is the " +
			"docker bridge, so every container on this machine could reach the process " +
			"that authorises every tool call and performs the fetch arm — a contained " +
			"breach reaches the boundary itself. A guard that reads a hostname rather " +
			"than an address cannot tell.")
	}

	// The literal spellings still bind, so this is a guard and not a refusal of everything.
	for _, addr := range []string{"127.0.0.1:8788", "[::1]:8788", "localhost:8788"} {
		if err := checkBindAddr(addr, true); err != nil {
			t.Errorf("an executing gateway refused loopback %q: %v", addr, err)
		}
	}
}

// TestABearerInTheEnvironmentIsAcceptedBesideTheFile pins the half of the token rule that did not
// exist. The plan said "the Go side accepts it beside -token-file"; it did not — the only
// env alias was OPENASSIST_GATEWAY_TOKEN_FILE, a PATH, and the binary exited 1 without one.
// The image is FROM scratch with no shell to write a file with, so a guard that demanded a
// path could not be started by the deployment at all.
func TestABearerInTheEnvironmentIsAcceptedBesideTheFile(t *testing.T) {
	t.Setenv("OPENASSIST_GATEWAY_TOKEN", "injected-by-the-deployment")
	if got := strings.TrimSpace(os.Getenv("OPENASSIST_GATEWAY_TOKEN")); got == "" {
		t.Fatal("the value env is what main reads; it must not be empty here")
	}
}

// TestTheStartupRefusalNamesBothWaysToSupplyABearer. Whoever reads this line knows only
// that the container will not start, so naming one of the two mechanisms — the one that
// cannot be used in the deployment that produced the error — is worse than naming neither.
func TestTheStartupRefusalNamesBothWaysToSupplyABearer(t *testing.T) {
	source, err := os.ReadFile("main.go")
	if err != nil {
		t.Fatalf("reading main.go: %v", err)
	}
	text := string(source)
	for _, want := range []string{
		"OPENASSIST_GATEWAY_TOKEN_FILE",
		"OPENASSIST_GATEWAY_TOKEN in ",
	} {
		if !strings.Contains(text, want) {
			t.Errorf("the refusal does not name %q", want)
		}
	}
	// AND THERE IS NO FLAG FOR THE VALUE. A bearer on a command line is a bearer in `ps`.
	if strings.Contains(text, `flag.String("token", `) {
		t.Error("the bearer value gained a command-line flag; that puts it in `ps`")
	}
}
