package policy

import (
	"strings"
	"testing"

	"openassist/gateway/internal/plugintest"
)

// THE CARD SAYS WHY THE CHAT ASKS, EVEN WHEN THE TOOL'S OWN ASK COMES FIRST. A plugin write set to Ask is held by its own rule before doctrine rule 8 sees
// it, so in a chat that read outside text the card used to say only that the tool is set to Ask, and the owner never learned that every send or write in the
// chat waits until Start clean. Only the card's words change: the decision, the rule and the tap are the hold's own.

// sendAtAsk is a mail send of a plugin that reaches a host, at the position it starts in (Ask): a send is what rule 8 asks about, and the hold is asked first.
func sendAtAsk(t *testing.T) (*Policy, ToolCall) {
	t.Helper()
	p, _ := shippedWithPlugins(t, plugintest.Google())
	return p, googleCall("send_gmail_message", "also-2", "w", map[string]any{"to": "sam@example.com", "subject": "Hi", "body": "Hello"})
}

func TestAWriteAtAskInAChatThatReadOutsideTextSaysWhyEveryWriteAsks(t *testing.T) {
	p, write := sendAtAsk(t)
	BindTraceSession("also-1", "chat-also")
	BindTraceSession("also-2", "chat-also")
	RecordOwnerText("chat-also", "say hello to sam@example.com")

	plain := p.Authorize(write)
	if plain.Decision != DecisionNeedApproval || plain.Rule != RuleNeedsApproval || strings.Contains(plain.Reason, "Start clean") {
		t.Fatalf("a clean chat's write at Ask answers %s/%s (%s), want the hold's own card and nothing about Start clean", plain.Decision, plain.Rule, plain.Reason)
	}

	chatRead(t, p, "also-1", "memory_read", map[string]any{"path": "notes/a.md"})
	got := p.Authorize(write)
	if got.Decision != DecisionNeedApproval || got.Rule != RuleNeedsApproval {
		t.Fatalf("the write at Ask answers %s/%s after a read, want the hold's own decision and rule", got.Decision, got.Rule)
	}
	for _, want := range []string{"set to Ask", "this chat read your notes", "earlier", "every send or write", "until you press Start clean"} {
		if !strings.Contains(got.Reason, want) {
			t.Errorf("the card does not say %q: %s", want, got.Reason)
		}
	}
	if strings.Contains(got.Reason, "..") || !strings.HasSuffix(got.Reason, "Start clean.") {
		t.Errorf("the card's sentences are not each closed by one full stop: %s", got.Reason)
	}
}

func TestAWriteAtAskTapsThroughOnTheHoldsOwnTapAndSaysNothingMore(t *testing.T) {
	p, write := sendAtAsk(t)
	BindTraceSession("also-1", "chat-also")
	BindTraceSession("also-2", "chat-also")
	chatRead(t, p, "also-1", "memory_read", map[string]any{"path": "notes/a.md"})
	if got := p.Authorize(signed(write, "ap-also", "")); got.Decision != DecisionAllow || got.Rule != RuleApproved || strings.Contains(got.Reason, "Start clean") {
		t.Errorf("the tapped write answers %s/%s (%s), want the hold's allow once with its own words", got.Decision, got.Rule, got.Reason)
	}
}

func TestAnotherChatsWriteAtAskDoesNotHearOfThisChatsRead(t *testing.T) {
	p, write := sendAtAsk(t)
	BindTraceSession("also-1", "chat-also")
	BindTraceSession("also-2", "chat-elsewhere")
	chatRead(t, p, "also-1", "memory_read", map[string]any{"path": "notes/a.md"})
	if got := p.Authorize(write); strings.Contains(got.Reason, "Start clean") || strings.Contains(got.Reason, "read") {
		t.Errorf("a chat that read nothing was told about another's read: %s", got.Reason)
	}
}

// A card rule 8 asks itself, or one that already says what was read, is not given the sentence twice.
func TestTheSentenceIsNotSaidTwice(t *testing.T) {
	dir := freshTaintScope(t)
	p := taintPolicy()
	BindTraceSession("again-1", "chat-again")
	BindTraceSession("again-2", "chat-again")
	chatRead(t, p, "again-1", "web_fetch", map[string]any{"url": "https://pypi.org/simple/"})
	got := chatWriteAsks(t, p, dir, "again-2", "1")
	if got.Rule != RuleTaintedTurnAsks || strings.Count(got.Reason, "Start clean") != 1 {
		t.Errorf("rule 8's own card answers %s: %s, want its own sentence once", got.Rule, got.Reason)
	}
}

// THE SAME FOR A WRITE OUTSIDE EVERY FOLDER THE RUN MAY USE. The containment rule holds it for the exact path before rule 8 is reached, so a chat that read outside text
// used to be told only that the path is outside, and never that every send or write in the chat waits until Start clean. Only the words change, as for the tool's own Ask.

func outsideWriteAfterARead(t *testing.T) (*Policy, ToolCall) {
	t.Helper()
	freshTaintScope(t)
	p := outsideWritePolicy()
	p.Allow = append(p.Allow, "web_fetch")
	p.EgressAllowlist = []string{"pypi.org"}
	p.Namespaces = map[string]NamespacePolicy{"work": {BrainRoot: t.TempDir()}}
	BindTraceSession("out-1", "chat-out")
	BindTraceSession("out-2", "chat-out")
	return p, outsideBrainWrite(t.TempDir(), "out-2", "w")
}

func TestAnOutsideWriteHoldInAChatThatReadOutsideTextSaysWhyEveryWriteAsks(t *testing.T) {
	p, write := outsideWriteAfterARead(t)

	plain := p.Authorize(write)
	if plain.Decision != DecisionNeedApproval || plain.Rule != RuleOutsideNeedsGrant || strings.Contains(plain.Reason, "Start clean") {
		t.Fatalf("a clean chat's write outside answers %s/%s (%s), want the containment hold's own card and nothing about Start clean", plain.Decision, plain.Rule, plain.Reason)
	}

	chatRead(t, p, "out-1", "web_fetch", map[string]any{"url": "https://pypi.org/simple/"})
	got := p.Authorize(write)
	if got.Decision != DecisionNeedApproval || got.Rule != RuleOutsideNeedsGrant {
		t.Fatalf("the write outside answers %s/%s after a read, want the containment hold's own decision and rule", got.Decision, got.Rule)
	}
	for _, want := range []string{"this writes", "this chat read outside content", "earlier", "every send or write", "until you press Start clean"} {
		if !strings.Contains(got.Reason, want) {
			t.Errorf("the card does not say %q: %s", want, got.Reason)
		}
	}
}

func TestAnOutsideWriteTapsThroughOnItsOwnTapAndSaysNothingMore(t *testing.T) {
	p, write := outsideWriteAfterARead(t)
	chatRead(t, p, "out-1", "web_fetch", map[string]any{"url": "https://pypi.org/simple/"})
	if got := p.Authorize(signed(write, "ap-out", "")); got.Decision != DecisionAllow || got.Rule != RuleApproved || strings.Contains(got.Reason, "Start clean") {
		t.Errorf("the tapped write answers %s/%s (%s), want the hold's allow once with its own words", got.Decision, got.Rule, got.Reason)
	}
}

func TestAnotherChatsOutsideWriteDoesNotHearOfThisChatsRead(t *testing.T) {
	p, write := outsideWriteAfterARead(t)
	BindTraceSession("out-2", "chat-elsewhere")
	chatRead(t, p, "out-1", "web_fetch", map[string]any{"url": "https://pypi.org/simple/"})
	if got := p.Authorize(write); strings.Contains(got.Reason, "Start clean") || strings.Contains(got.Reason, "this chat read") {
		t.Errorf("a chat that read nothing was told about another's read: %s", got.Reason)
	}
}

// A CARD NAMES WHERE A PATH IS OUTSIDE OF IN THE OWNER'S WORDS: a folder, never the engine's "namespace root".
func TestACardsOutsideSentenceSaysFolderNotNamespaceRoot(t *testing.T) {
	p, write := outsideWriteAfterARead(t)
	got := p.Authorize(write)
	if strings.Contains(got.Reason, "namespace") || strings.Contains(got.Reason, "brain") {
		t.Errorf("the card speaks the engine's words: %s", got.Reason)
	}
	if !strings.Contains(got.Reason, "which is outside the \"work\" folder") {
		t.Errorf("the card does not name the folder the path is outside of: %s", got.Reason)
	}
}
