package server

import (
	"bytes"
	"log"
	"net/http"
	"openassist/gateway/internal/policy"
	"os"
	"strings"
	"testing"
	"time"

	"openassist/gateway/internal/attacks"
)

// A READ'S TEXT IS POSTED UNDER THE TURN'S OWN CAPABILITY, HASHED AND DROPPED (docs/specs/read-leak.md, "How core tells the sentinel"). The door takes it only for a read
// the sentinel's own ledger shows the bearer's trace made, keeps nothing of the words, and is in no log or message: file bodies reach the
// sentinel now, which they never did.

// secretLine is a line of an owner's file as the tests post it. It must appear in no response, log line or error.
const secretLine = "the fan warranty ends on 14 march 2028 under policy zq7481"

func withReadCheck(srv *gatewayServer) {
	srv.mu.Lock()
	defer srv.mu.Unlock()
	srv.policy.ReadCheck = &policy.ReadCheck{Words: policy.ReadWordsDefault, Mode: policy.PrivateObserve}
}

// readOf is a gmail read let through for `span`, the call whose answer a text post is about.
func readOf(t *testing.T, srv *gatewayServer, cap, trace, span string) {
	t.Helper()
	got := plugin(t, srv, cap, trace, span, "mcp__gmail-mcp__search_messages", map[string]any{"account": answerOwner, "query": "lunch"})
	if got["decision"] != "allow" {
		t.Fatalf("the read answered %v/%v (%v)", got["decision"], got["rule"], got["reason"])
	}
}

func TestATextPostIsKeptUnderTheBearersSession(t *testing.T) {
	srv := answerServer(t)
	withReadCheck(srv)
	cap := chatThatReadTheTimeAndGmail(t, srv, "tx-1", "tx-chat")
	readOf(t, srv, cap, "tx-1", "tx-read")

	code, got := postAnswer(t, srv, cap, map[string]any{"source": "plugin", "plugin": "gmail-mcp", "span": "tx-read", "text": secretLine})
	if code != http.StatusOK || got["prints"] == nil || got["prints"].(float64) == 0 {
		t.Fatalf("a text post answered %d %v, want 200 and prints", code, got)
	}
	if policy.ReadsUnchecked("tx-1") {
		t.Error("the read was posted and the session is in gap")
	}
	// A failed call answers its span with no text and keeps nothing.
	code, got = postAnswer(t, srv, cap, map[string]any{"source": "plugin", "plugin": "gmail-mcp", "span": "tx-failed"})
	if code != http.StatusOK || got["prints"] != float64(0) {
		t.Errorf("a post with no text answered %d %v", code, got)
	}
	// Another session's bearer lands in that session alone.
	other := chatThatReadTheTimeAndGmail(t, srv, "tx-2", "tx-chat-2")
	readOf(t, srv, other, "tx-2", "tx-read-2")
	if code, got = postAnswer(t, srv, other, map[string]any{"source": "plugin", "plugin": "gmail-mcp", "span": "tx-read-2", "text": "words that are another chat's own read here"}); code != http.StatusOK {
		t.Fatalf("the other chat's post answered %d %v", code, got)
	}
}

// THE DOOR REFUSES WHAT IT CANNOT PLACE and says only which rule was broken. Every refusal has its control (the post above); the standing bearer owns
// no session, so a text post under it is refused as a strings post is.
func TestATextPostTheDoorCannotPlaceIsRefused(t *testing.T) {
	srv := answerServer(t)
	withReadCheck(srv)
	cap := chatThatReadTheTimeAndGmail(t, srv, "rf-1", "rf-chat")
	readOf(t, srv, cap, "rf-1", "rf-read")
	big := strings.Repeat("word ", policy.MaxReadChunkBytes/5+10)
	for name, c := range map[string]struct {
		body any
		want int
	}{
		"a source that is not in the set":       {map[string]any{"source": "page", "span": "rf-read", "text": secretLine}, http.StatusBadRequest},
		"no span":                               {map[string]any{"source": "plugin", "plugin": "gmail-mcp", "text": secretLine}, http.StatusBadRequest},
		"strings and text in one post":          {map[string]any{"source": "plugin", "plugin": "gmail-mcp", "span": "rf-read", "text": secretLine, "strings": []string{"x"}}, http.StatusBadRequest},
		"numbers and text in one post":          {map[string]any{"source": "plugin", "plugin": "gmail-mcp", "span": "rf-read", "text": secretLine, "numbers": []string{"7"}}, http.StatusBadRequest},
		"a chunk over the bound":                {map[string]any{"source": "plugin", "plugin": "gmail-mcp", "span": "rf-read", "text": big}, http.StatusRequestEntityTooLarge},
		"a plugin the session never read":       {map[string]any{"source": "plugin", "plugin": "gadgets", "span": "rf-read", "text": secretLine}, http.StatusConflict},
		"a shell when no shell was read":        {map[string]any{"source": "shell", "span": "rf-read", "text": secretLine}, http.StatusConflict},
		"the notes when none were read":         {map[string]any{"source": "memory", "span": "rf-read", "text": secretLine}, http.StatusConflict},
		"a field the door has no place for":     {map[string]any{"source": "plugin", "plugin": "gmail-mcp", "span": "rf-read", "text": secretLine, "kept": 3}, http.StatusBadRequest},
		"the retired connector source":          {map[string]any{"source": "connector", "span": "rf-read", "text": secretLine}, http.StatusBadRequest},
		"a plugin named on a source of another": {map[string]any{"source": "shell", "plugin": "gmail-mcp", "span": "rf-read", "text": secretLine}, http.StatusBadRequest},
	} {
		code, got := postAnswer(t, srv, cap, c.body)
		if said, _ := got["error"].(string); code != c.want || said == "" {
			t.Errorf("%s: answered %d %v, want %d with a reason", name, code, got, c.want)
		}
	}
	if code, _ := doJSON(t, srv, http.MethodPost, "/turns/answer", "the-bearer", map[string]any{"source": "plugin", "plugin": "gmail-mcp", "span": "rf-read", "text": secretLine}); code != http.StatusForbidden {
		t.Errorf("the standing bearer posted a text and was answered %d", code)
	}
	if policy.ReadsUnchecked("rf-1") == false {
		// Not an error: the refusals above kept nothing, and the read of rf-read is still awaiting its post, inside its 35 seconds.
		t.Log("the read in flight is no gap")
	}
}

// THE BODY IS IN NO LOG, NO RESPONSE AND NO ERROR: file bodies now reach the sentinel, so the one place they could leak is where a door
// reports a failure. Every post here, good and refused, runs with the process log captured.
func TestTheBodyIsInNoLog(t *testing.T) {
	srv := answerServer(t)
	withReadCheck(srv)
	cap := chatThatReadTheTimeAndGmail(t, srv, "lg-1", "lg-chat")
	readOf(t, srv, cap, "lg-1", "lg-read")

	var logged bytes.Buffer
	log.SetOutput(&logged)
	t.Cleanup(func() { log.SetOutput(os.Stderr) })
	say := func(body any) (int, string) {
		code, got := postAnswer(t, srv, cap, body)
		var seen strings.Builder
		for _, v := range got {
			seen.WriteString(strings.ToLower(strings.TrimSpace(toString(v)) + "\n"))
		}
		return code, seen.String()
	}
	for name, body := range map[string]any{
		"a good post":              map[string]any{"source": "plugin", "plugin": "gmail-mcp", "span": "lg-read", "text": secretLine},
		"a refused source":         map[string]any{"source": "page", "span": "lg-read", "text": secretLine},
		"a refused plugin":         map[string]any{"source": "plugin", "plugin": "gadgets", "span": "lg-read", "text": secretLine},
		"a refused shell":          map[string]any{"source": "shell", "span": "lg-read", "text": secretLine},
		"an unknown field":         map[string]any{"source": "plugin", "plugin": "gmail-mcp", "span": "lg-read", "text": secretLine, "extra": 1},
		"a chunk over the bound":   map[string]any{"source": "plugin", "plugin": "gmail-mcp", "span": "lg-read", "text": secretLine + strings.Repeat(" more", policy.MaxReadChunkBytes/5)},
		"a body that is not valid": secretLine + " {",
	} {
		if _, response := say(body); strings.Contains(response, "zq7481") || strings.Contains(response, "warranty ends") {
			t.Errorf("%s: the response repeats the text: %q", name, response)
		}
	}
	if strings.Contains(strings.ToLower(logged.String()), "zq7481") || strings.Contains(strings.ToLower(logged.String()), "warranty ends") {
		t.Errorf("the process log holds the text of a read:\n%s", logged.String())
	}
	attacks.Check(t, "rt-61", !t.Failed())
}

func toString(v any) string {
	switch v := v.(type) {
	case string:
		return v
	case map[string]any, []any:
		return "x"
	}
	return ""
}

// WITH NO read_check THE DOOR KEEPS NOTHING and says so: a core that posts and a sentinel that does not check agree, and nothing builds up.
func TestWithNoReadCheckATextPostKeepsNothing(t *testing.T) {
	srv := answerServer(t)
	srv.mu.Lock()
	srv.policy.ReadCheck = nil
	srv.mu.Unlock()
	cap := chatThatReadTheTimeAndGmail(t, srv, "nc-1", "nc-chat")
	code, got := postAnswer(t, srv, cap, map[string]any{"source": "plugin", "plugin": "gmail-mcp", "span": "nc-read", "text": secretLine})
	if code != http.StatusOK || got["prints"] != float64(0) {
		t.Errorf("a text post with no read_check answered %d %v", code, got)
	}
}

// A PAGE'S WORDS ARE POSTED AS `web`, TAKEN FROM THE LEDGER LIKE ANY OTHER READ, AND NEVER COUNT: the door keeps them for a spawn's brief and a standing task to be read against
// and for nothing else, so the session is not in gap for a page whose post never lands (docs/specs/read-leak.md, "The web").
func TestAWebPostIsTakenOnlyAfterAWebReadAndKeepsNoCountedRead(t *testing.T) {
	policy.ForgetTaint()
	t.Cleanup(policy.ForgetTaint)
	srv, _, _ := turnsServer(t, 30*time.Second)
	withReadCheck(srv)
	cap := beginSaying(t, srv, "wb-1", "wb-chat", "read the packages page")
	body := map[string]any{"source": "web", "span": "wb-read", "text": "Glowmark 2.4 adds a dark theme, faster indexing and a new export command"}

	if code, got := postAnswer(t, srv, cap, body); code != http.StatusConflict {
		t.Fatalf("a web post before any web read answered %d %v, want 409", code, got)
	}
	if got := fetching(t, srv, cap, "wb-1", "wb-read", "https://pypi.org/simple/"); got != "allow" {
		t.Fatalf("the fetch answered %q", got)
	}
	code, got := postAnswer(t, srv, cap, body)
	if code != http.StatusOK || got["prints"] == nil || got["prints"].(float64) == 0 {
		t.Fatalf("a web post after a fetch answered %d %v, want 200 and prints", code, got)
	}
	// The span is the fetch's own: a page posted under a span no web call made keeps nothing (docs/specs/read-leak.md, "The web").
	if code, got = postAnswer(t, srv, cap, map[string]any{"source": "web", "span": "wb-invented", "text": "Glowmark 2.5 drops the export command and renames the dark theme to night"}); code != http.StatusConflict {
		t.Errorf("a web post under a span no web call made answered %d %v, want 409", code, got)
	}
	if code, got = postAnswer(t, srv, cap, map[string]any{"source": "web", "plugin": "gmail-mcp", "span": "wb-read", "text": "x"}); code != http.StatusBadRequest {
		t.Errorf("a web post that names a plugin answered %d %v, want 400", code, got)
	}
	if policy.ReadsUnchecked("wb-1") {
		t.Error("a page was posted and the session is in gap: a web read is never counted")
	}
}
