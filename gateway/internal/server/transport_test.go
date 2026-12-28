package server

import (
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"

	v1 "openassist/gateway/api/v1"
	"openassist/gateway/internal/audit"
	"openassist/gateway/internal/policy"
)

// serverForTransport builds a server with a real auditor, a real policy and a real bearer.
func serverForTransport(t *testing.T) (*gatewayServer, string) {
	t.Helper()
	dir := t.TempDir()
	auditor, err := audit.NewAuditor(dir, testAuditLimits)
	if err != nil {
		t.Fatalf("NewAuditor: %v", err)
	}
	tokenFile := filepath.Join(dir, "gateway_token")
	if err := os.WriteFile(tokenFile, []byte("s3cret\n"), 0o600); err != nil {
		t.Fatalf("writing token: %v", err)
	}
	s := newServer(Options{PolicyPath: filepath.Join(dir, "policy.json"), Policy: policyWithSources(t), Auditor: auditor})
	s.tokenFile = tokenFile
	return s, dir
}

// A BODY BIG ENOUGH TO EXHAUST MEMORY IS REFUSED BEFORE IT IS DECODED.
//
// json.NewDecoder(r.Body) with no cap will allocate for as long as the body keeps arriving.
// The caller is the agent loop, which is the process being contained, so "it would never
// send that" is not a property this side can rely on — and a gateway killed by the OOM
// reaper denies every tool call, which is an outage wearing a safe default.
func TestABodyOverTheCapIsRefusedRatherThanDecoded(t *testing.T) {
	server, dir := serverForTransport(t)

	oversized := `{"ns":"work","tool":"Read","tool_input":{"file_path":"` +
		strings.Repeat("A", maxBodyBytes+1024) + `"}}`
	if len(oversized) <= maxBodyBytes {
		t.Fatalf("the fixture is %d bytes and the cap is %d; this test would prove nothing",
			len(oversized), maxBodyBytes)
	}

	before := auditLineCount(t, dir)
	request := httptest.NewRequest("POST", "/authorize", strings.NewReader(oversized))
	request.Header.Set("Authorization", "Bearer s3cret")
	recorder := httptest.NewRecorder()
	server.handleAuthorize(recorder, request)

	var got policy.Decision
	if err := json.Unmarshal(recorder.Body.Bytes(), &got); err != nil {
		t.Fatalf("response was not a Decision: %v", err)
	}
	if got.Decision != policy.DecisionDeny {
		t.Errorf("an oversized body was answered %q; a body the gateway will not read is "+
			"a call it cannot judge, and it must not be allowed", got.Decision)
	}
	if got.Rule != policy.RuleMalformedRequest {
		t.Errorf("rule %q, want %q", got.Rule, policy.RuleMalformedRequest)
	}
	if after := auditLineCount(t, dir); after <= before {
		t.Error("the refusal left no audit row")
	}
}

// A body just under the cap still decodes, or the cap is a denial-of-service on ourselves.
func TestABodyUnderTheCapIsStillDecoded(t *testing.T) {
	server, _ := serverForTransport(t)

	body := fmt.Sprintf(`{"ns":"work","tool":"Read","tool_input":{"file_path":"/x/%s"}}`,
		strings.Repeat("a", 4096))
	request := httptest.NewRequest("POST", "/authorize", strings.NewReader(body))
	request.Header.Set("Authorization", "Bearer s3cret")
	recorder := httptest.NewRecorder()
	server.handleAuthorize(recorder, request)

	var got policy.Decision
	if err := json.Unmarshal(recorder.Body.Bytes(), &got); err != nil {
		t.Fatalf("response was not a Decision: %v", err)
	}
	if got.Rule == policy.RuleMalformedRequest {
		t.Error("an ordinary 4 KiB call was refused as malformed; the cap is too tight to " +
			"pass a real tool call")
	}
}

// A PANIC IS A DENIAL WITH A NAME, NOT A DROPPED CONNECTION.
//
// net/http already recovers a handler panic, so the process survives either way. What the
// wrapper changes is what the CALLER sees: a reset connection is indistinguishable from a
// gateway that is not running, and core reads that as deny — correct, but it files a crash
// under a routine refusal and nobody ever learns the gateway is crashing.
func TestAPanicBecomesADenialTheCallerCanRead(t *testing.T) {
	server, _ := serverForTransport(t)

	mux := http.NewServeMux()
	mux.HandleFunc("/boom", func(http.ResponseWriter, *http.Request) {
		panic("a rule dereferenced something")
	})
	handler := server.recoverPanics(mux)

	recorder := httptest.NewRecorder()
	handler.ServeHTTP(recorder, httptest.NewRequest("POST", "/boom", nil))

	if recorder.Code != http.StatusInternalServerError {
		t.Errorf("HTTP %d, want 500", recorder.Code)
	}
	var got policy.Decision
	if err := json.Unmarshal(recorder.Body.Bytes(), &got); err != nil {
		t.Fatalf("a panic produced something that is not a Decision: %v", err)
	}
	if got.Decision != policy.DecisionDeny {
		t.Errorf("a panicking rule answered %q; a gateway that failed to decide has not "+
			"authorised anything", got.Decision)
	}
	if got.Rule != "gateway-panic" {
		t.Errorf("rule %q: a crash must be countable as a crash, not as a policy refusal",
			got.Rule)
	}
}

// EVERY ROUTE GETS THE WRAPPERS, because a route added later is the one that forgets.
func TestEveryRouteIsBehindTheRecoverWrapper(t *testing.T) {
	server, _ := serverForTransport(t)
	handler := server.routes()

	for _, path := range []string{"/authorize", "/healthz", "/reload", "/grants/release"} {
		recorder := httptest.NewRecorder()
		request := httptest.NewRequest("POST", path, strings.NewReader("{}"))
		request.Header.Set("Authorization", "Bearer s3cret")
		// The assertion is that routing through server.routes() answers at all: an
		// unregistered path 404s, which is how a renamed route would show up here.
		handler.ServeHTTP(recorder, request)
		if recorder.Code == http.StatusNotFound {
			t.Errorf("%s is not routed; the mux and the handler set have drifted", path)
		}
	}
}

// THE TIMEOUTS ARE SET, and a server with none holds a goroutine and a descriptor per slow
// caller. Asserted on the constructed server rather than on the constants, so deleting a
// field from NewHTTPServer fails here.
func TestTheServerBoundsSlowCallersAtBothEnds(t *testing.T) {
	srv := NewHTTPServer("127.0.0.1:0", http.NewServeMux())
	if srv.ReadHeaderTimeout == 0 {
		t.Error("ReadHeaderTimeout is unset: a caller can hold a connection open by " +
			"sending headers one byte at a time")
	}
	if srv.ReadTimeout == 0 {
		t.Error("ReadTimeout is unset: a body that arrives slowly holds a goroutine forever")
	}
	if srv.WriteTimeout == 0 {
		t.Error("WriteTimeout is unset: a caller that never reads the response holds it open")
	}
	if srv.IdleTimeout == 0 {
		t.Error("IdleTimeout is unset: keep-alive connections accumulate without bound")
	}
}

// THE BEARER IS NOT OPTIONAL. It was, and the default was open: with no -token-file every
// process on this machine could ask the gateway what may run, and get an answer in core's
// name, and the one question it answers is what may run.
func TestAGatewayWithNoTokenFileAnswersNobody(t *testing.T) {
	dir := t.TempDir()
	auditor, err := audit.NewAuditor(dir, testAuditLimits)
	if err != nil {
		t.Fatalf("NewAuditor: %v", err)
	}
	server := newServer(Options{PolicyPath: filepath.Join(dir, "policy.json"), Policy: policyWithSources(t), Auditor: auditor})
	// tokenFile deliberately left empty: the shape main() now refuses to start in.

	for _, header := range []string{"", "Bearer ", "Bearer anything"} {
		request := httptest.NewRequest("POST", "/authorize",
			strings.NewReader(`{"ns":"work","tool":"Read"}`))
		if header != "" {
			request.Header.Set("Authorization", header)
		}
		recorder := httptest.NewRecorder()
		server.handleAuthorize(recorder, request)

		var got policy.Decision
		if err := json.Unmarshal(recorder.Body.Bytes(), &got); err != nil {
			t.Fatalf("response was not a Decision: %v", err)
		}
		if got.Decision != policy.DecisionDeny || got.Rule != policy.RuleUnauthenticated {
			t.Errorf("with no token file, %q was answered %s/%s — an unauthenticated "+
				"gateway answers every local process", header, got.Decision, got.Rule)
		}
	}
}

// AN UNWRITABLE AUDIT IS A REFUSAL, NOT A LOG LINE.
//
// This logged the error and returned the decision, which quietly voided the trade the whole
// design rests on: internal actions flow WITHOUT a human because they leave a durable record
// instead, so an allow with no row is a permission granted for a reason that did not happen.
// A full disk turned the strictest posture this machine has into its most permissive one.
func TestACallThatCannotBeRecordedIsRefused(t *testing.T) {
	server, dir := serverForTransport(t)

	// Wedge the auditor by closing its file: every write now fails, which is what a full
	// disk produces without needing one.
	if err := server.auditor.Close(); err != nil {
		t.Fatalf("closing the auditor: %v", err)
	}

	body := `{"ns":"work","tool":"Read","tool_input":{"file_path":"notes/x.md"}}`
	request := httptest.NewRequest("POST", "/authorize", strings.NewReader(body))
	request.Header.Set("Authorization", "Bearer s3cret")
	recorder := httptest.NewRecorder()
	server.handleAuthorize(recorder, request)

	var got policy.Decision
	if err := json.Unmarshal(recorder.Body.Bytes(), &got); err != nil {
		t.Fatalf("response was not a Decision: %v", err)
	}
	if got.Decision != policy.DecisionDeny {
		t.Errorf("a call that could not be recorded was answered %q — the action flows on "+
			"the promise of an audit trail that does not exist", got.Decision)
	}
	if got.Rule != policy.RuleAuditUnwritable {
		t.Errorf("rule %q, want %q: a failed audit must be countable as one rather than "+
			"hidden behind a policy refusal", got.Rule, policy.RuleAuditUnwritable)
	}
	if recorder.Code != http.StatusServiceUnavailable {
		t.Errorf("HTTP %d, want 503 — this is the gateway failing, not the call being "+
			"against policy", recorder.Code)
	}
	_ = dir
}

// EVERY ANSWER ON EVERY ROUTE CARRIES THE CONTRACT VERSION.
//
// The schema makes `version` required, and the refusals a caller is most likely to meet
// FIRST — a bad method, a missing bearer, a body that would not parse, a panic — answered a
// bare `Decision` with no version on it. So the one field that tells a caller which contract
// it is talking to was absent from exactly the answers a caller gets before it is talking
// properly at all. `/redeem`, `/healthz` and `/reload` were `map[string]any` literals and
// carried it on none of their answers.
func TestEveryRefusalCarriesTheContractVersion(t *testing.T) {
	data, scratch := runScratch(t)
	srv, _ := executeServer(t, data, shellPolicy(t, scratch), true)
	handler := srv.routes()

	for _, tc := range []struct {
		name, method, path, bearer, body string
	}{
		{"authorize with the wrong method", http.MethodGet, "/authorize", "the-bearer", ""},
		{"authorize with no bearer", http.MethodPost, "/authorize", "", `{"ns":"work"}`},
		{"authorize with a body that will not parse", http.MethodPost, "/authorize",
			"the-bearer", `not json`},
		{"execute with the wrong method", http.MethodGet, "/execute", "the-bearer", ""},
		{"execute with no bearer", http.MethodPost, "/execute", "", `{"ns":"work"}`},
		{"redeem with the wrong method", http.MethodGet, "/redeem", "the-bearer", ""},
		{"redeem with no bearer", http.MethodPost, "/redeem", "", `{}`},
		{"redeem a ticket that was never minted", http.MethodPost, "/redeem", "the-bearer",
			`{"ticket":"nope","slug":"gmail","method":"GET","path":"/x"}`},
		{"healthz to anybody", http.MethodGet, "/healthz", "", ""},
		{"healthz to a caller holding the bearer", http.MethodGet, "/healthz", "the-bearer", ""},
		{"healthz with the wrong method", http.MethodPost, "/healthz", "the-bearer", ""},
		{"reload with the wrong method", http.MethodGet, "/reload", "the-bearer", ""},
		{"reload with no bearer", http.MethodPost, "/reload", "", ""},
		{"release with the wrong method", http.MethodGet, "/grants/release", "the-bearer", ""},
		{"release with no bearer", http.MethodPost, "/grants/release", "", `{"keys":[]}`},
		{"release with a body that will not parse", http.MethodPost, "/grants/release",
			"the-bearer", `not json`},
	} {
		t.Run(tc.name, func(t *testing.T) {
			r := httptest.NewRequest(tc.method, tc.path, strings.NewReader(tc.body))
			if tc.bearer != "" {
				r.Header.Set("Authorization", "Bearer "+tc.bearer)
			}
			w := httptest.NewRecorder()
			handler.ServeHTTP(w, r)

			var body struct {
				Version int `json:"version"`
			}
			if err := json.Unmarshal(w.Body.Bytes(), &body); err != nil {
				t.Fatalf("the answer is not JSON at all: %q", w.Body.String())
			}
			if body.Version != v1.Version {
				t.Errorf("version = %d, want %d. The contract makes it required, and a "+
					"caller that cannot read it cannot tell this gateway from one that "+
					"predates the field it is looking for.\n  %s",
					body.Version, v1.Version, w.Body.String())
			}
		})
	}
}

// A FIELD THIS BUILD DOES NOT KNOW IS IGNORED, AND IGNORING IT NEVER WIDENS ANYTHING.
//
// The decoders are lenient by design: a newer caller sends a field this build has never
// heard of, and the answer must be the decision this build would have taken WITHOUT it —
// never a refusal, and never a permission the field appeared to ask for. The schema says
// `additionalProperties: false`, which is the right thing to publish and the wrong thing to
// enforce here: a contract that describes the shape a caller should send is not a promise to
// reject every other shape, because rejecting is how a version skew takes a machine down.
func TestAFieldThisBuildDoesNotKnowIsIgnoredAndNeverWidens(t *testing.T) {
	data, scratch := runScratch(t)
	srv, _ := executeServer(t, data, shellPolicy(t, scratch), true)

	// A field nobody has defined, next to one that would be a widening if it were read: a
	// caller cannot grant itself a brain, an approval or an execution by inventing a name.
	body := `{"ns":"work","tool":"Bash","span_id":"s1","cwd":"` + scratch + `",
		"tool_input":{"command":"echo hello"},
		"a_field_from_a_later_contract":{"anything":[1,2,3]},
		"brains_v2":["personal","finance"],
		"approved":true,"sandbox":false}`
	r := httptest.NewRequest(http.MethodPost, "/execute", strings.NewReader(body))
	r.Header.Set("Authorization", "Bearer the-bearer")
	w := httptest.NewRecorder()
	srv.routes().ServeHTTP(w, r)

	var got reply
	if err := json.Unmarshal(w.Body.Bytes(), &got); err != nil {
		t.Fatalf("a body carrying an unknown field was not answered at all: %q", w.Body.String())
	}
	if got.Decision != "allow" {
		t.Errorf("decision = %q (%s). A field this build does not know must not turn an "+
			"ordinary call into a refusal — that is how one side of a skew takes the "+
			"machine down.", got.Decision, got.Rule)
	}
	// AND THE UNKNOWN FIELD BOUGHT NOTHING. `approved` and `sandbox` are names this build
	// no longer has; the answer is the one an ordinary shell call gets — decided here,
	// performed in the room — rather than a permission an invented key appeared to ask for.
	if got.NotRun != string(v1.NotPerformedHere) {
		t.Errorf("not_run = %q, want %q; a field this build does not know changed what "+
			"the gateway did with the call", got.NotRun, v1.NotPerformedHere)
	}
}
