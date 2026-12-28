package server

import (
	"fmt"
	"net/http"
	"strings"
	"testing"

	v1 "openassist/gateway/api/v1"
	"openassist/gateway/internal/policy"
)

// rootJob is a root_only job (config/policy.json's plugin-install and space-watch are two) under a scope of its own.
const rootJob = "rooted"

// A ROOT-ONLY MINT IS A FRESH ROOT: /turns/begin for a root_only job that names a parent trace or span is refused
// and mints nothing, so no chat run's taint or lineage reaches it. The control is the same mint with no parent,
// served as job:rooted under its own scope.
func TestARootOnlyMintThatNamesAParentIsRefused(t *testing.T) {
	srv := jobServer(t)
	pol := srv.currentPolicy()
	pol.Scopes[rootJob] = policy.Scope{Tools: []string{"memory_read"}}
	pol.Jobs[rootJob] = policy.Job{Scope: rootJob, TTLSecsMax: 600, RootOnly: true}
	for label, req := range map[string]v1.TurnBeginRequest{
		"a parent trace": {TraceID: "rooted-1", Job: rootJob, ParentTraceID: "chat-1"},
		"a parent span":  {TraceID: "rooted-2", Job: rootJob, ParentSpanID: "span-1"},
		"a depth":        {TraceID: "rooted-3", Job: rootJob, Depth: 1},
	} {
		code, got := beginJob(t, srv, req)
		if code != http.StatusBadRequest || got["capability"] != nil || !strings.Contains(got["error"].(string), "root") {
			t.Errorf("%s: %d %v, want a 400 naming the root-only rule", label, code, got)
		}
		if srv.capabilities.Known(req.TraceID) {
			t.Errorf("%s: the refused mint left a capability behind", label)
		}
	}
	code, got := beginJob(t, srv, v1.TurnBeginRequest{TraceID: "rooted-3", Job: rootJob})
	tok, _ := got["capability"].(string)
	if code != http.StatusOK || tok == "" {
		t.Fatalf("control: the parentless mint answered %d: %v", code, got)
	}
	if g, _ := srv.capabilities.Grant(tok, srv.turnGrace); g.Principal != "job:rooted" || g.Scope != rootJob {
		t.Errorf("control: the mint holds %+v", g)
	}
}

// ROOT-ONLY MEANS FRESH: a root_only mint that names no parent but reuses a live svc:agent trace is refused and
// leaves that trace's grant as it was, so the job never inherits a chat run's taint, lineage or grants.
// The control is a re-mint of the job's own live trace, which keeps job:rooted.
func TestARootOnlyMintOfALiveChatTraceIsRefused(t *testing.T) {
	srv := jobServer(t)
	pol := srv.currentPolicy()
	pol.Scopes[rootJob] = policy.Scope{Tools: []string{"memory_read"}}
	pol.Jobs[rootJob] = policy.Job{Scope: rootJob, TTLSecsMax: 600, RootOnly: true}
	_ = begin(t, srv, "the-bearer", "chat-live")
	chat := srv.capabilities.GrantOf("chat-live")
	code, got := beginJob(t, srv, v1.TurnBeginRequest{TraceID: "chat-live", Job: rootJob})
	if code == http.StatusOK || got["capability"] != nil || !strings.Contains(fmt.Sprint(got["error"]), "fresh") {
		t.Errorf("a root-only mint of a live chat trace answered %d: %v, want refused naming a fresh root", code, got)
	}
	if g := srv.capabilities.GrantOf("chat-live"); g != chat {
		t.Errorf("the refused mint changed the chat trace's grant from %+v to %+v", chat, g)
	}
	for i := 0; i < 2; i++ {
		code, got = beginJob(t, srv, v1.TurnBeginRequest{TraceID: "rooted-live", Job: rootJob})
		if code != http.StatusOK || got["capability"] == nil {
			t.Fatalf("control, mint %d of its own trace: %d %v", i, code, got)
		}
	}
	if g := srv.capabilities.GrantOf("rooted-live"); g.Principal != "job:rooted" {
		t.Errorf("control: the re-minted trace holds %+v", g)
	}
}
