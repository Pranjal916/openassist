package server

import (
	"context"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"

	v1 "openassist/gateway/api/v1"
	"openassist/gateway/internal/hops"
	"openassist/gateway/internal/policy"
)

// asCaller sends body the way a hop-socket caller named caller does ("" is TCP: nothing named).
func asCaller(t *testing.T, srv *gatewayServer, caller, path, bearer string, body any) (int, map[string]any) {
	t.Helper()
	raw, _ := json.Marshal(body)
	r := httptest.NewRequest(http.MethodPost, path, strings.NewReader(string(raw)))
	if caller != "" {
		r = r.WithContext(hops.WithCaller(context.Background(), caller))
	}
	if bearer != "" {
		r.Header.Set("Authorization", "Bearer "+bearer)
	}
	w := httptest.NewRecorder()
	srv.routes().ServeHTTP(w, r)
	var got map[string]any
	_ = json.Unmarshal(w.Body.Bytes(), &got)
	return w.Code, got
}

// principalsFor reads the `principal` key of every audit row carrying span; "-" is a row with no
// such key at all (omitted, not empty).
func principalsFor(t *testing.T, dir, span string) []string {
	t.Helper()
	matches, _ := filepath.Glob(filepath.Join(dir, "audit", "gateway-*.jsonl"))
	var out []string
	for _, path := range matches {
		body, err := os.ReadFile(path)
		if err != nil {
			t.Fatal(err)
		}
		for _, line := range strings.Split(strings.TrimSpace(string(body)), "\n") {
			var row map[string]any
			if json.Unmarshal([]byte(line), &row) != nil || row["span_id"] != span {
				continue
			}
			p, ok := row["principal"].(string)
			if !ok {
				p = "-"
			}
			out = append(out, p)
		}
	}
	return out
}

// EVERY ROW NAMES THE PRINCIPAL THAT ACTED, THROUGH THE REAL HANDLERS. A capability's rows carry
// the principal it was minted for (the caller that began the turn), the standing bearer's carry
// the hop caller that presented it, TCP carries svc:trusted, and a refusal before authentication
// names no one. Negative controls: two minters differ, and the unauthenticated row is "-".
func TestAuditRowsNameThePrincipalThatActed(t *testing.T) {
	data, scratch := runScratch(t)
	pol := policyWithSources(t)
	pol.Allow = append(pol.Allow, "web_fetch")
	pol.Namespaces = map[string]policy.NamespacePolicy{"work": {ExtraRoots: []string{scratch}}}
	pol.EgressAllowlist = []string{"pypi.org"}
	srv, dir := executeServer(t, data, pol, false)

	fetch := func(trace, span string) policy.ToolCall {
		return policy.ToolCall{TraceID: trace, SpanID: span, Ns: "work", Tool: "web_fetch",
			ToolInput: map[string]any{"url": "https://pypi.org/simple/"}}
	}
	mint := func(caller, trace string) string {
		code, got := asCaller(t, srv, caller, "/turns/begin", "the-bearer", v1.TurnBeginRequest{TraceID: trace})
		tok, _ := got["capability"].(string)
		if code != http.StatusOK || tok == "" {
			t.Fatalf("/turns/begin as %q: %d %v", caller, code, got)
		}
		return tok
	}
	authorize := func(caller, bearer string, call policy.ToolCall) int {
		code, _ := asCaller(t, srv, caller, "/authorize", bearer, call)
		return code
	}
	only := func(span, want string) {
		t.Helper()
		got := principalsFor(t, dir, span)
		if len(got) != 1 || got[0] != want {
			t.Errorf("%s: principal = %v, want [%s]", span, got, want)
		}
	}

	if c := authorize("console", "the-bearer", fetch("t-b", "bearer-console")); c != http.StatusOK {
		t.Fatalf("/authorize under the bearer: %d", c)
	}
	only("bearer-console", "svc:console")
	authorize("", "the-bearer", fetch("t-b2", "bearer-tcp"))
	only("bearer-tcp", "svc:trusted")

	capConsole := mint("console", "cap-console")
	capAgent := mint("agent", "cap-agent")
	if c := authorize("", capConsole, fetch("cap-console", "cap-c")); c != http.StatusOK {
		t.Fatalf("/authorize under a console capability: %d", c)
	}
	authorize("", capAgent, fetch("cap-agent", "cap-a"))
	only("cap-c", "svc:console") // the minter's, whoever presents it
	only("cap-a", "svc:agent")

	// A refusal after the capability authenticated still names it; one before names no one.
	authorize("", capConsole, fetch("someone-elses", "cap-mismatch"))
	only("cap-mismatch", "svc:console")
	if c := authorize("", "", fetch("t", "anon")); c != http.StatusUnauthorized {
		t.Fatalf("no bearer: %d", c)
	}
	if got := principalsFor(t, dir, ""); len(got) == 0 || got[len(got)-1] != "-" {
		t.Errorf("the unauthenticated refusal names a principal: %v", got)
	}

	// /turns/check hands the principal to hostd, and a dead capability names none.
	code, got := asCaller(t, srv, "", "/turns/check", "the-bearer", v1.TurnCheckRequest{Capability: capAgent})
	if code != http.StatusOK || got["principal"] != "svc:agent" {
		t.Errorf("/turns/check of a live capability = %d %v, want principal svc:agent", code, got)
	}
	_, got = asCaller(t, srv, "", "/turns/check", "the-bearer", v1.TurnCheckRequest{Capability: "forged"})
	if _, named := got["principal"]; named || got["ok"] == true {
		t.Errorf("/turns/check of a forged capability = %v, want not ok and no principal", got)
	}
}
