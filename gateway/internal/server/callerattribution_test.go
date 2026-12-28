package server

import (
	"encoding/json"
	"net/http"
	"os"
	"path/filepath"
	"sort"
	"strings"
	"testing"

	"openassist/gateway/internal/attacks"
	"openassist/gateway/internal/audit"
	"openassist/gateway/internal/policy"
)

// auditCallersFor reads every "caller" field of the audit rows carrying this span id, in
// file order — the only way to observe from OUTSIDE the audit package what RecordAs actually
// attributed a row to. Mirrors searchanswer_test.go's searchedOutcome.
func auditCallersFor(t *testing.T, dir, span string) []string {
	t.Helper()
	matches, err := filepath.Glob(filepath.Join(dir, "audit", "gateway-*.jsonl"))
	if err != nil {
		t.Fatalf("looking for audit files: %v", err)
	}
	var out []string
	for _, path := range matches {
		body, err := os.ReadFile(path)
		if err != nil {
			t.Fatalf("reading %s: %v", path, err)
		}
		for _, line := range strings.Split(strings.TrimSpace(string(body)), "\n") {
			if line == "" {
				continue
			}
			var row struct {
				SpanID string `json:"span_id"`
				Caller string `json:"caller"`
			}
			if json.Unmarshal([]byte(line), &row) == nil && row.SpanID == span {
				out = append(out, row.Caller)
			}
		}
	}
	return out
}

// lastAuditCaller reads the "caller" field of the LAST line the audit log currently holds —
// for a refusal written before the request body was ever decoded, which carries no span id
// of its own to look up by.
func lastAuditCaller(t *testing.T, dir string) string {
	t.Helper()
	matches, err := filepath.Glob(filepath.Join(dir, "audit", "gateway-*.jsonl"))
	if err != nil {
		t.Fatalf("looking for audit files: %v", err)
	}
	sort.Strings(matches)
	var last string
	for _, path := range matches {
		body, err := os.ReadFile(path)
		if err != nil {
			t.Fatalf("reading %s: %v", path, err)
		}
		for _, line := range strings.Split(strings.TrimSpace(string(body)), "\n") {
			if line != "" {
				last = line
			}
		}
	}
	if last == "" {
		t.Fatal("the audit log holds no rows at all")
	}
	var row struct {
		Caller string `json:"caller"`
	}
	if err := json.Unmarshal([]byte(last), &row); err != nil {
		t.Fatalf("decoding %q: %v", last, err)
	}
	return row.Caller
}

// THE CALLER KEY IS NEVER A TRACE ID, THROUGH THE REAL HANDLER. fairness_test.go's own
// TestTheCallerKeyIsNeverATraceID calls RecordAs directly, which proves the audit package
// does not re-key by c.TraceID — but that package never sees how a call was authenticated,
// so it cannot prove bearerOrCapability actually derives the right key. Mutating
// handleAuthorize to attribute by `"trace:" + call.TraceID` instead leaves that audit-level
// wall, and the rest of the server suite, green: this wall is what catches it.
func TestAuthorizeAttributesRowsByAuthenticationNeverByTraceID(t *testing.T) {
	data, scratch := runScratch(t)
	pol := policyWithSources(t)
	pol.Allow = append(pol.Allow, "web_fetch")
	pol.Namespaces = map[string]policy.NamespacePolicy{"work": {ExtraRoots: []string{scratch}}}
	pol.EgressAllowlist = []string{"pypi.org"}
	srv, dir := executeServer(t, data, pol, false)

	fetchCall := func(trace, span string) policy.ToolCall {
		return policy.ToolCall{TraceID: trace, SpanID: span, Ns: "work", Tool: "web_fetch",
			ToolInput: map[string]any{"url": "https://pypi.org/simple/"}}
	}

	holds := true

	// THE STANDING BEARER, TWO DIFFERENT TRACES: both rows land under bearer:trusted, never
	// under either trace id.
	if code, got := doJSON(t, srv, http.MethodPost, "/authorize", "the-bearer",
		fetchCall("trace-A", "bearer-1")); code != http.StatusOK {
		t.Fatalf("/authorize under the bearer (trace-A): %d %v", code, got)
	}
	if code, got := doJSON(t, srv, http.MethodPost, "/authorize", "the-bearer",
		fetchCall("trace-B", "bearer-2")); code != http.StatusOK {
		t.Fatalf("/authorize under the bearer (trace-B): %d %v", code, got)
	}
	for _, span := range []string{"bearer-1", "bearer-2"} {
		callers := auditCallersFor(t, dir, span)
		if len(callers) == 0 || callers[0] != audit.CallerTrustedBearer {
			t.Errorf("%s: caller = %v, want [%s]", span, callers, audit.CallerTrustedBearer)
			holds = false
		}
	}

	// A MINTED CAPABILITY: its own trace succeeds, a mismatched trace is refused
	// (trace-not-yours) — BOTH rows land under the same cap:<hash> key, never under either
	// trace id and never under the bearer's own key. The refusal still carries the
	// capability's key because bearerOrCapability derives it before the trace is ever
	// checked against what the capability was minted for.
	cap1 := begin(t, srv, "the-bearer", "cap-trace")
	if code, got := doJSON(t, srv, http.MethodPost, "/authorize", cap1,
		fetchCall("cap-trace", "cap-own")); code != http.StatusOK {
		t.Fatalf("/authorize under the capability's own trace: %d %v", code, got)
	}
	code, got := doJSON(t, srv, http.MethodPost, "/authorize", cap1,
		fetchCall("someone-elses-trace", "cap-mismatch"))
	if code != http.StatusForbidden || got["rule"] != policy.RuleTraceNotYours {
		t.Fatalf("/authorize under a mismatched trace: got %d/%v, want 403/trace-not-yours", code, got["rule"])
	}

	ownCallers := auditCallersFor(t, dir, "cap-own")
	mismatchCallers := auditCallersFor(t, dir, "cap-mismatch")
	if len(ownCallers) == 0 || len(mismatchCallers) == 0 {
		t.Fatalf("missing rows: own=%v mismatch=%v", ownCallers, mismatchCallers)
	}
	capKey := ownCallers[0]
	if !strings.HasPrefix(capKey, "cap:") {
		t.Errorf("the capability's own row was not attributed to a cap: key: %q", capKey)
		holds = false
	}
	if capKey == audit.CallerTrustedBearer || capKey == audit.CallerAnonymous {
		t.Errorf("the capability's key must never equal a reserved bucket: %q", capKey)
		holds = false
	}
	if mismatchCallers[0] != capKey {
		t.Errorf("the mismatched-trace refusal: caller = %q, want the same %q its own call used",
			mismatchCallers[0], capKey)
		holds = false
	}

	// ANON: no bearer at all. The refusal fires before the body is ever decoded
	// (handleAuthorize checks the bearer first), so this row carries no span id to look up
	// by — read the LAST line the file now holds instead, which is this refusal's own.
	if code, got := doJSON(t, srv, http.MethodPost, "/authorize", "",
		fetchCall("whatever-trace", "anon-1")); code != http.StatusUnauthorized {
		t.Fatalf("/authorize with no bearer: got %d %v, want 401", code, got)
	}
	if caller := lastAuditCaller(t, dir); caller != audit.CallerAnonymous {
		t.Errorf("the unauthenticated refusal: caller = %q, want %q", caller, audit.CallerAnonymous)
		holds = false
	}

	// NEGATIVE CONTROL: two DIFFERENT capabilities get two DIFFERENT keys. Without this, a
	// bug that attributed every capability to the same fixed string would still pass every
	// assertion above.
	cap2 := begin(t, srv, "the-bearer", "cap-trace-2")
	if code, got := doJSON(t, srv, http.MethodPost, "/authorize", cap2,
		fetchCall("cap-trace-2", "cap2-own")); code != http.StatusOK {
		t.Fatalf("/authorize under the second capability's own trace: %d %v", code, got)
	}
	cap2Callers := auditCallersFor(t, dir, "cap2-own")
	if len(cap2Callers) == 0 {
		t.Fatal("missing row for the second capability")
	}
	if cap2Callers[0] == capKey {
		t.Error("two different capabilities were attributed to the same key")
		holds = false
	}

	attacks.Check(t, "gh-582", holds)
}
