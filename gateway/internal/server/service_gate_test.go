package server

import (
	"encoding/json"
	"io"
	"net"
	"net/http"
	"openassist/gateway/internal/attacks"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"testing"
	"time"

	"openassist/gateway/internal/hops"
	"openassist/gateway/internal/plugintest"
	"openassist/gateway/internal/policy"
)

// chanListener hands out connections a test pushes in, each tagged as a gated listener would
// tag it (hops.NamedConnForTest), so a request travels the real http.Server and ConnContext.
type chanListener struct {
	conns chan net.Conn
	once  sync.Once
}

func (l *chanListener) Accept() (net.Conn, error) {
	c, ok := <-l.conns
	if !ok {
		return nil, net.ErrClosed
	}
	return c, nil
}
func (l *chanListener) Close() error   { l.once.Do(func() { close(l.conns) }); return nil }
func (l *chanListener) Addr() net.Addr { return &net.UnixAddr{Name: "test", Net: "unix"} }

// serveNamed serves srv over connections named by the socket, and returns a call function:
// call(caller, method, path, bearer, body) -> status, body.
func serveNamed(t *testing.T, srv *gatewayServer) func(caller, path, bearer, body string) (int, string) {
	t.Helper()
	ln := &chanListener{conns: make(chan net.Conn)}
	hs := &http.Server{Handler: srv.routes(), ConnContext: hops.ConnContext}
	go hs.Serve(ln)
	t.Cleanup(func() { hs.Close(); ln.Close() })
	return func(caller, path, bearer, body string) (int, string) {
		client := &http.Client{Timeout: 10 * time.Second, Transport: &http.Transport{
			DisableKeepAlives: true,
			Dial: func(string, string) (net.Conn, error) {
				a, b := net.Pipe()
				if caller != "" {
					b = hops.NamedConnForTest(b, caller)
				}
				ln.conns <- b
				return a, nil
			}}}
		req, _ := http.NewRequest(http.MethodPost, "http://sentinel"+path, strings.NewReader(body))
		req.Header.Set("Content-Type", "application/json")
		if bearer != "" {
			req.Header.Set("Authorization", "Bearer "+bearer)
		}
		resp, err := client.Do(req)
		if err != nil {
			t.Fatalf("%s %s as %q: %v", req.Method, path, caller, err)
		}
		defer resp.Body.Close()
		out, _ := io.ReadAll(resp.Body)
		return resp.StatusCode, string(out)
	}
}

// shippedGrantsServer is the shipped policy behind the real handlers, over a plugin store holding these plugins (the store sits
// beside the overlay).
func shippedGrantsServer(t *testing.T, plugins ...*plugintest.Plugin) *gatewayServer {
	t.Helper()
	data, _ := runScratch(t)
	if len(plugins) > 0 {
		policyDir := t.TempDir()
		t.Setenv("OPENASSIST_POLICY_OVERLAY", filepath.Join(policyDir, "policy-overlay.json"))
		for _, plugin := range plugins {
			plugin.Install(t, policyDir)
		}
	}
	pol, err := policy.LoadPolicy(filepath.Join("..", "..", "..", "config", "policy.json"))
	if err != nil {
		t.Fatalf("loading the shipped policy: %v", err)
	}
	srv, _ := executeServer(t, data, pol, true)
	return srv
}

func refusedAsNotGranted(code int, body string) bool {
	var r struct {
		Rule string `json:"rule"`
	}
	_ = json.Unmarshal([]byte(body), &r)
	return code == http.StatusForbidden && r.Rule == policy.RuleServiceNotGranted
}

// A SERVICE THE SOCKET NAMES IS ADMITTED ONLY TO THE ROUTES THE POLICY GRANTS IT, through the
// real server and the real handlers. Every refusal has its control: the same route for the
// service that is granted it, and a caller nothing named.
func TestAServiceOnARouteThePolicyDoesNotGrantItIsRefused(t *testing.T) {
	srv := shippedGrantsServer(t)
	call := serveNamed(t, srv)
	dir := os.Getenv("OPENASSIST_DATA_DIR")

	begin := `{"trace_id":"t-vault-remint"}`
	for _, c := range []struct{ caller, path string }{
		{"vault", "/turns/begin"}, // the vault holds the standing bearer and is not a minting service
		{"agent", "/reload"},
		{"agent", "/turns/begin"},
		{"edge", "/authorize"},
		{"room", "/authorize"},
		{"vault", "/reload"},
	} {
		code, body := call(c.caller, c.path, "the-bearer", begin)
		if !refusedAsNotGranted(code, body) {
			t.Errorf("%s on %s: HTTP %d %s, want 403 service-not-granted", c.caller, c.path, code, body)
		}
		if got := lastAuditCaller(t, dir); got != "bearer:"+c.caller {
			t.Errorf("%s on %s was audited under %q, want bearer:%s", c.caller, c.path, got, c.caller)
		}
	}

	// Controls: granted pairs reach their handlers, and an unnamed (TCP) caller is unchanged.
	if code, body := call("console", "/turns/begin", "the-bearer", begin); code != http.StatusOK ||
		!strings.Contains(body, "capability") {
		t.Errorf("control: console on /turns/begin: HTTP %d %s, want a minted capability", code, body)
	}
	if code, body := call("agent", "/authorize", "", `{}`); refusedAsNotGranted(code, body) {
		t.Errorf("control: agent on /authorize was refused by the gate: %s", body)
	}
	if code, body := call("", "/turns/begin", "the-bearer", `{"trace_id":"t-tcp"}`); code != http.StatusOK {
		t.Errorf("control: an unnamed caller on /turns/begin: HTTP %d %s, want it unchanged", code, body)
	}
	attacks.Check(t, "idn-05", !t.Failed())
}

// THE VAULT'S STANDING BEARER CANNOT RE-MINT A LIVE TRACE'S CAPABILITY: the console mints, the
// vault's attempt is refused, and the capability the console minted is still the live one.
func TestTheVaultCannotReMintACapabilityForALiveTrace(t *testing.T) {
	srv := shippedGrantsServer(t)
	call := serveNamed(t, srv)
	code, body := call("console", "/turns/begin", "the-bearer", `{"trace_id":"t-live"}`)
	var first struct {
		Capability string `json:"capability"`
	}
	if code != http.StatusOK || json.Unmarshal([]byte(body), &first) != nil || first.Capability == "" {
		t.Fatalf("the console could not mint: %d %s", code, body)
	}
	if code, body := call("vault", "/turns/begin", "the-bearer", `{"trace_id":"t-live"}`); !refusedAsNotGranted(code, body) {
		t.Fatalf("the vault re-minted: %d %s", code, body)
	}
	if _, _, _, _, _, live := srv.capabilities.Check(first.Capability, srv.turnGrace); !live {
		t.Error("the refused re-mint ended the console's capability")
	}
	attacks.Check(t, "idn-07", !t.Failed())
}

// A /RELOAD THAT CHANGES THE services BLOCK IS REFUSED NAMING THE KEY; one that leaves it alone
// applies. The refused reload leaves the running grants as they were.
func TestAReloadRefusesAChangedServicesBlockNamingTheKey(t *testing.T) {
	data, _ := runScratch(t)
	raw, err := os.ReadFile(filepath.Join("..", "..", "..", "config", "policy.json"))
	if err != nil {
		t.Fatal(err)
	}
	config := filepath.Join(data, "policy.json")
	write := func(body string) {
		if err := os.WriteFile(config, []byte(body), 0o644); err != nil {
			t.Fatal(err)
		}
	}
	write(string(raw))
	// the policy's connectors sit beside it
	if err := os.CopyFS(filepath.Join(data, "connectors"), os.DirFS(filepath.Join("..", "..", "..", "config", "connectors"))); err != nil {
		t.Fatal(err)
	}
	pol, err := policy.LoadPolicy(config)
	if err != nil {
		t.Fatal(err)
	}
	srv, _ := executeServer(t, data, pol, true)
	srv.policyPath = config
	call := serveNamed(t, srv)

	if code, body := call("console", "/reload", "the-bearer", ""); code != http.StatusOK {
		t.Fatalf("control: an unchanged block was refused: %d %s", code, body)
	}
	widened := strings.Replace(string(raw), `"vault": ["/redeem"`, `"vault": ["/turns/begin", "/redeem"`, 1)
	if widened == string(raw) {
		t.Fatal("the fixture did not change")
	}
	write(widened)
	code, body := call("console", "/reload", "the-bearer", "")
	if code != http.StatusInternalServerError || !strings.Contains(body, "services.sentinel.vault") {
		t.Fatalf("a widened block: %d %s, want a refusal naming services.sentinel.vault", code, body)
	}
	if srv.currentPolicy().ServiceGrants.Allows("vault", "/turns/begin") {
		t.Error("a refused reload widened the running grants")
	}
	write(strings.Replace(string(raw), `"services": {`, `"unused_services": {`, 1))
	if code, _ := call("console", "/reload", "the-bearer", ""); code != http.StatusInternalServerError {
		t.Errorf("a dropped block: %d, want a refusal", code)
	}
	attacks.Check(t, "idn-05", !t.Failed())
}
