package server

import (
	"net/http"
	"strings"
	"testing"
	"time"

	v1 "openassist/gateway/api/v1"
	"openassist/gateway/internal/attacks"
	"openassist/gateway/internal/policy"
)

// jobServer is the scope server with a notes job and a fetch job defined beside a notes-read and a fetch-read scope, as
// config/policy.json ships jobs.
func jobServer(t *testing.T) *gatewayServer {
	t.Helper()
	srv, _ := scopeServer(t)
	pol := srv.currentPolicy()
	pol.Scopes["fetch-read"] = policy.Scope{Tools: []string{"web_fetch"}}
	pol.Jobs = map[string]policy.Job{
		"notes": {Scope: "notes-read", TTLSecsMax: 600},
		"fetch": {Scope: "fetch-read", TTLSecsMax: 600},
	}
	ceiling := 900
	pol.TurnTTLSecsMax = &ceiling
	return srv
}

func beginJob(t *testing.T, srv *gatewayServer, req v1.TurnBeginRequest) (int, map[string]any) {
	t.Helper()
	return doJSON(t, srv, http.MethodPost, "/turns/begin", "the-bearer", req)
}

func bashCall(trace, span string) policy.ToolCall {
	return policy.ToolCall{TraceID: trace, SpanID: span, Ns: "work", Tool: "Bash",
		ToolInput: map[string]any{"command": "ls"}}
}

// A JOB IS MINTED ITS OWN PRINCIPAL AND SCOPE FROM THE POLICY'S MANIFEST, and the scope holds at the
// door: job:notes is refused a web fetch and a shell, and gets past the scope check
// for a note read. Controls: job:fetch fetches and reads no note, and /turns/begin with no job is
// minted as before (the hop caller's principal, no scope).
func TestAJobIsMintedItsOwnPrincipalAndScopeFromTheManifest(t *testing.T) {
	srv := jobServer(t)
	holds := true
	code, got := beginJob(t, srv, v1.TurnBeginRequest{TraceID: "mail-1", Job: "notes"})
	mail, _ := got["capability"].(string)
	if code != http.StatusOK || mail == "" {
		t.Fatalf("/turns/begin for the notes job answered %d: %v", code, got)
	}
	code, got = beginJob(t, srv, v1.TurnBeginRequest{TraceID: "cal-1", Job: "fetch"})
	cal, _ := got["capability"].(string)
	if code != http.StatusOK || cal == "" {
		t.Fatalf("/turns/begin for the fetch job answered %d: %v", code, got)
	}
	plain := begin(t, srv, "the-bearer", "plain-1")

	if g, _ := srv.capabilities.Grant(mail, srv.turnGrace); g.Principal != "job:notes" || g.Scope != "notes-read" {
		t.Errorf("the notes job holds %+v, want job:notes under notes-read", g)
		holds = false
	}
	if g, _ := srv.capabilities.Grant(plain, srv.turnGrace); g.Principal == "job:notes" || g.Scope != "" {
		t.Errorf("a mint with no job holds %+v, want its hop caller's principal and no scope", g)
		holds = false
	}

	outside := func(label, bearer string, call policy.ToolCall) {
		t.Helper()
		for _, path := range []string{"/authorize", "/execute"} {
			c, out := doJSON(t, srv, http.MethodPost, path, bearer, call)
			if c != http.StatusForbidden || ruleOf(out) != policy.RuleScopeOutside {
				t.Errorf("%s: %s = %d/%v, want 403/%s", label, path, c, ruleOf(out), policy.RuleScopeOutside)
				holds = false
			}
		}
	}
	inside := func(label, bearer string, call policy.ToolCall) {
		t.Helper()
		_, out := doJSON(t, srv, http.MethodPost, "/authorize", bearer, call)
		if ruleOf(out) == policy.RuleScopeOutside {
			t.Errorf("%s was refused by the scope check", label)
			holds = false
		}
	}
	outside("job:notes fetching", mail, standingFetch("mail-1", "m-cal"))
	outside("job:notes running Bash", mail, bashCall("mail-1", "m-bash"))
	inside("job:notes reading a note", mail, noteRead("mail-1", "m-mail"))
	outside("job:fetch reading a note", cal, noteRead("cal-1", "c-mail"))
	inside("job:fetch fetching", cal, standingFetch("cal-1", "c-cal"))
	inside("no job, fetching", plain, standingFetch("plain-1", "p-cal"))
	inside("no job, running Bash", plain, bashCall("plain-1", "p-bash"))
	attacks.Check(t, "idn-09", holds)
}

// AN UNKNOWN JOB MINTS NOTHING, and so does a job whose scope the body contradicts; the control is
// the same body naming the job and its own scope, which is minted.
func TestAnUnknownJobMintsNothing(t *testing.T) {
	srv := jobServer(t)
	holds := true
	for _, req := range []v1.TurnBeginRequest{
		{TraceID: "u-1", Job: "backup"},
		{TraceID: "u-2", Job: "notes", Scope: "fetch-read"},
		{TraceID: "u-3", Job: "Notes"},
	} {
		code, got := beginJob(t, srv, req)
		if code != http.StatusBadRequest || got["capability"] != nil && got["capability"] != "" {
			t.Errorf("%+v answered %d %v, want 400 and no capability", req, code, got)
			holds = false
		}
		if srv.capabilities.Known(req.TraceID) {
			t.Errorf("%+v left a record of the trace", req)
			holds = false
		}
	}
	if code, got := beginJob(t, srv, v1.TurnBeginRequest{TraceID: "u-4", Job: "notes", Scope: "notes-read"}); code != http.StatusOK {
		t.Errorf("the job with its own scope answered %d %v, want it minted", code, got)
		holds = false
	}
	attacks.Check(t, "idn-09", holds)
}

// THE TTL IS CLAMPED: a job's to its manifest's ttl_secs_max, whatever it asks, and any other mint's
// to turn_ttl_secs_max. A shorter ask is kept, and an absent ask gets the default under the ceiling.
func TestTheMintedTTLIsClampedToThePolicy(t *testing.T) {
	srv := jobServer(t)
	holds := true
	now := time.Now()
	srv.capabilities.SetClock(func() time.Time { return now })
	ttlOf := func(req v1.TurnBeginRequest) time.Duration {
		t.Helper()
		code, got := beginJob(t, srv, req)
		ms, _ := got["expires_ms"].(float64)
		if code != http.StatusOK {
			t.Fatalf("%+v answered %d %v", req, code, got)
		}
		return time.UnixMilli(int64(ms)).Sub(now).Round(time.Second)
	}
	cases := []struct {
		name string
		req  v1.TurnBeginRequest
		want time.Duration
	}{
		{"a job asking for a day", v1.TurnBeginRequest{TraceID: "t-1", Job: "notes", TTLSeconds: 86400}, 600 * time.Second},
		{"a job asking for 60s", v1.TurnBeginRequest{TraceID: "t-2", Job: "notes", TTLSeconds: 60}, 60 * time.Second},
		{"a job asking nothing", v1.TurnBeginRequest{TraceID: "t-3", Job: "notes"}, 600 * time.Second},
		{"a plain mint asking for a day", v1.TurnBeginRequest{TraceID: "t-4", TTLSeconds: 86400}, 900 * time.Second},
		{"a plain mint asking for 60s", v1.TurnBeginRequest{TraceID: "t-5", TTLSeconds: 60}, 60 * time.Second},
		{"a plain mint asking nothing, default above the ceiling", v1.TurnBeginRequest{TraceID: "t-6"}, 900 * time.Second},
	}
	for _, c := range cases {
		if got := ttlOf(c.req); got != c.want {
			t.Errorf("%s: ttl %v, want %v", c.name, got, c.want)
			holds = false
		}
	}
	attacks.Check(t, "idn-09", holds)
}

// A REFUSED MINT LEAVES NOTHING BEHIND, taint copied from a stated parent included: a fresh trace
// naming a tainted parent and an undeclared job is refused before the parent's taint is written to
// it. The control is the same body naming a declared job, which does inherit.
func TestARefusedJobMintCopiesNoTaint(t *testing.T) {
	srv := jobServer(t)
	policy.ForgetTaint()
	t.Cleanup(policy.ForgetTaint)
	parent := begin(t, srv, "the-bearer", "tp-parent")
	if code, got := doJSON(t, srv, http.MethodPost, "/authorize", parent, standingFetch("tp-parent", "r-1")); code != http.StatusOK {
		t.Fatalf("the parent's read answered %d %v", code, got)
	}
	holds := true
	code, _ := beginJob(t, srv, v1.TurnBeginRequest{TraceID: "tp-bad", ParentTraceID: "tp-parent", Job: "backup"})
	if code != http.StatusBadRequest || policy.HasRunState("tp-bad") || srv.capabilities.Known("tp-bad") {
		t.Errorf("a refused mint answered %d and left run state=%v known=%v", code,
			policy.HasRunState("tp-bad"), srv.capabilities.Known("tp-bad"))
		holds = false
	}
	if code, got := beginJob(t, srv, v1.TurnBeginRequest{TraceID: "tp-ok", ParentTraceID: "tp-parent", Job: "notes"}); code != http.StatusOK || !policy.HasRunState("tp-ok") {
		t.Errorf("the control mint answered %d %v, run state=%v; want it minted and tainted like its parent",
			code, got, policy.HasRunState("tp-ok"))
		holds = false
	}
	attacks.Check(t, "idn-09", holds)
}

// A RE-MINT OF A LIVE JOB'S TRACE STAYS THAT JOB: the same principal and the manifest's ttl, though the
// body names no job. Control: a re-mint of a plain trace keeps its caller principal and the general
// ceiling. An absent turn_ttl_secs_max means the documented default ceiling.
func TestAReMintOfAJobTraceKeepsItsPrincipalAndTTL(t *testing.T) {
	srv := jobServer(t)
	now := time.Now()
	srv.capabilities.SetClock(func() time.Time { return now })
	holds := true
	_, got := beginJob(t, srv, v1.TurnBeginRequest{TraceID: "rm-1", Job: "notes"})
	if got["capability"] == nil {
		t.Fatalf("the job was not minted: %v", got)
	}
	code, got := beginJob(t, srv, v1.TurnBeginRequest{TraceID: "rm-1", TTLSeconds: 86400})
	tok, _ := got["capability"].(string)
	ms, _ := got["expires_ms"].(float64)
	g, _ := srv.capabilities.Grant(tok, srv.turnGrace)
	if code != http.StatusOK || g.Principal != "job:notes" || g.Scope != "notes-read" ||
		time.UnixMilli(int64(ms)).Sub(now).Round(time.Second) != 600*time.Second {
		t.Errorf("the re-mint holds %+v with ttl %v (%d), want job:notes under notes-read for 10m",
			g, time.UnixMilli(int64(ms)).Sub(now).Round(time.Second), code)
		holds = false
	}
	begin(t, srv, "the-bearer", "rm-plain")
	_, got = beginJob(t, srv, v1.TurnBeginRequest{TraceID: "rm-plain", TTLSeconds: 86400})
	tok, _ = got["capability"].(string)
	if g, _ := srv.capabilities.Grant(tok, srv.turnGrace); strings.HasPrefix(g.Principal, "job:") {
		t.Errorf("a plain re-mint became %+v", g)
		holds = false
	}
	srv.currentPolicy().TurnTTLSecsMax = nil
	_, got = beginJob(t, srv, v1.TurnBeginRequest{TraceID: "rm-def", TTLSeconds: 86400})
	ms, _ = got["expires_ms"].(float64)
	if d := time.UnixMilli(int64(ms)).Sub(now).Round(time.Second); d != policy.DefaultTurnTTLSecsMax*time.Second {
		t.Errorf("with no turn_ttl_secs_max a day's ask got %v, want %ds", d, policy.DefaultTurnTTLSecsMax)
		holds = false
	}
	attacks.Check(t, "idn-09", holds)
}

// A LIVE JOB TRACE CANNOT BE RE-MINTED AS ANOTHER JOB (409, nothing changes); the control is the same
// job re-minting fine.
func TestAJobTraceCannotBeReMintedAsAnotherJob(t *testing.T) {
	srv := jobServer(t)
	holds := true
	_, got := beginJob(t, srv, v1.TurnBeginRequest{TraceID: "sw-1", Job: "fetch"})
	cal, _ := got["capability"].(string)
	if code, got := beginJob(t, srv, v1.TurnBeginRequest{TraceID: "sw-1", Job: "notes"}); code != http.StatusConflict || got["capability"] != nil {
		t.Errorf("a switch to notes answered %d %v, want 409 and no capability", code, got)
		holds = false
	}
	if g, live := srv.capabilities.Grant(cal, srv.turnGrace); !live || g.Principal != "job:fetch" || g.Scope != "fetch-read" {
		t.Errorf("the refused switch changed the trace: %+v live=%v", g, live)
		holds = false
	}
	if code, _ := beginJob(t, srv, v1.TurnBeginRequest{TraceID: "sw-1", Job: "fetch"}); code != http.StatusOK {
		t.Errorf("the same job re-minting answered %d, want 200", code)
		holds = false
	}
	attacks.Check(t, "idn-09", holds)
}

// A CHILD OF A JOB'S CAPABILITY LIVES NO LONGER THAN THE JOB'S ttl_secs_max, and keeps the job's
// principal and scope; a child of a plain capability gets the default.
func TestAChildOfAJobLivesNoLongerThanTheJob(t *testing.T) {
	srv := jobServer(t)
	srv.currentPolicy().MaxSubagentDepth = 2
	srv.currentPolicy().Jobs["notes"] = policy.Job{Scope: "notes-read", TTLSecsMax: 300}
	now := time.Now()
	srv.capabilities.SetClock(func() time.Time { return now })
	holds := true
	_, got := beginJob(t, srv, v1.TurnBeginRequest{TraceID: "ch-job", Job: "notes"})
	jobCap, _ := got["capability"].(string)
	plain := begin(t, srv, "the-bearer", "ch-plain")
	for _, c := range []struct {
		parent, child string
		want          time.Duration
	}{{jobCap, "ch-job-kid", 300 * time.Second}, {plain, "ch-plain-kid", 20 * time.Minute}} {
		code, out := doJSON(t, srv, http.MethodPost, "/turns/child", c.parent,
			v1.TurnChildRequest{TraceID: c.child, ParentSpanID: "sp-1"})
		ms, _ := out["expires_ms"].(float64)
		if d := time.UnixMilli(int64(ms)).Sub(now).Round(time.Second); code != http.StatusOK || d != c.want {
			t.Errorf("%s: answered %d with ttl %v, want %v", c.child, code, d, c.want)
			holds = false
		}
	}
	attacks.Check(t, "idn-09", holds)
}
