package policy

import (
	"fmt"
	"slices"
	"testing"
)

// manualChat is a chat that has read nothing, its turn `trace` bound to `mode` by its mint.
func manualChat(t *testing.T, mode string) *Policy {
	t.Helper()
	freshScope(t)
	ForgetTaint()
	ForgetModes()
	t.Cleanup(ForgetTaint)
	t.Cleanup(ForgetModes)
	t.Setenv("OPENASSIST_WORKSPACE", "")
	p := workspacePolicy(t)
	BindTraceSession("t-m1", "chat-m")
	BindTraceMode("t-m1", "chat-m", mode, false)
	return p
}

// MANUAL IS CLAUDE CODE'S `default`: every edit and command asks, a read-only line runs, and the card offers the chat grants.
func TestManualAsksBeforeEveryEditAndCommand(t *testing.T) {
	p := manualChat(t, ModeManual)
	for _, line := range []string{"ls", "cat README.md", "git status", "find . -name '*.md'", "head -3 a.txt | grep x"} {
		if got := p.Authorize(runnerLine("t-m1", "s-r", line)); got.Decision != DecisionAllow {
			t.Errorf("%q in Manual answered %s/%s; a read-only line runs", line, got.Decision, got.Rule)
		}
	}
	held := p.Authorize(runnerLine("t-m1", "s-1", "mkdir notes"))
	if held.Decision != DecisionNeedApproval || held.Rule != RuleManualAsks || held.ChatClass != CaseWorkspaceWrite ||
		!slices.Equal(held.ChatPrefixes, []string{"mkdir"}) {
		t.Fatalf("`mkdir notes` in Manual answered %s/%s offering %q %v; want manual-asks offering workspace edits and `mkdir`",
			held.Decision, held.Rule, held.ChatClass, held.ChatPrefixes)
	}
	if v := p.Preview(runnerLine("t-m1", "s-1", "mkdir notes")); v.ChatClass != held.ChatClass {
		t.Fatalf("Preview offers %q; the hold offers %q", v.ChatClass, held.ChatClass)
	}
	if got := p.Authorize(runnerLine("t-m1", "s-2", "sleep 1")); got.Rule != RuleManualAsks || got.ChatClass != CaseCommand {
		t.Fatalf("`sleep 1` in Manual answered %s/%s offering %q; want manual-asks offering commands", got.Decision, got.Rule, got.ChatClass)
	}
	// Every other mode, and a trace nothing bound, never reach it.
	for _, mode := range []string{ModeAcceptEdits, ModeAuto, ModePlan} {
		p := manualChat(t, mode)
		for _, line := range []string{"mkdir notes", "sleep 1"} {
			if got := p.Authorize(runnerLine("t-m1", "s-o", line)); got.Rule == RuleManualAsks || mode != ModePlan && got.Decision != DecisionAllow {
				t.Errorf("%q under %s answered %s/%s", line, mode, got.Decision, got.Rule)
			}
		}
	}
	p = manualChat(t, ModeManual)
	if got := p.Authorize(runnerLine("t-unbound", "s-u", "mkdir notes")); got.Rule == RuleManualAsks {
		t.Errorf("a trace nothing bound answered manual-asks")
	}
	// The host driver's shell is no mode's.
	if got := p.Authorize(shellCall("/workspace", "t-m1", "s-h", "mkdir notes")); got.Rule == RuleManualAsks {
		t.Errorf("the host shell answered manual-asks")
	}
}

// "Allow workspace edits for this chat" covers the next message's edits, and only edits; "commands" covers commands.
func TestManualsClassGrantCoversTheNextMessage(t *testing.T) {
	p := manualChat(t, ModeManual)
	if got := p.Authorize(signed(runnerLine("t-m1", "s-1", "mkdir notes"), "911", ScopeChat)); got.Decision != DecisionAllow {
		t.Fatalf("the tapped call answered %s/%s", got.Decision, got.Rule)
	}
	BindTraceSession("t-m2", "chat-m")
	BindTraceMode("t-m2", "chat-m", "", false)
	for _, line := range []string{"mkdir other", "touch notes/a.md"} {
		if got := p.Authorize(runnerLine("t-m2", "s-2", line)); got.Decision != DecisionAllow || got.Rule != RuleAllowed {
			t.Errorf("%q after the class grant answered %s/%s", line, got.Decision, got.Rule)
		}
	}
	if got := p.Authorize(runnerLine("t-m2", "s-3", "sleep 1")); got.Rule != RuleManualAsks {
		t.Fatalf("a command rode the workspace-edits grant: %s/%s", got.Decision, got.Rule)
	}
	if got := p.Authorize(signed(runnerLine("t-m2", "s-3", "sleep 1"), "912", ScopeChat)); got.Decision != DecisionAllow {
		t.Fatalf("the tapped command answered %s/%s", got.Decision, got.Rule)
	}
	if got := p.Authorize(runnerLine("t-m2", "s-4", "sleep 2")); got.Decision != DecisionAllow {
		t.Fatalf("the next command after the commands grant answered %s/%s", got.Decision, got.Rule)
	}
	ReleaseRunGrants([]string{SessionKey("chat-m")})
	if got := p.Authorize(runnerLine("t-m2", "s-5", "mkdir third")); got.Rule != RuleManualAsks {
		t.Fatalf("after Start clean `mkdir third` answered %s/%s", got.Decision, got.Rule)
	}
}

// "Don't ask again for `mkdir`" covers the next `mkdir` and nothing else.
func TestManualsPrefixGrantCoversTheNextOne(t *testing.T) {
	p := manualChat(t, ModeManual)
	if got := p.Authorize(signed(runnerLine("t-m1", "s-1", "mkdir notes"), "913", ScopeChatPrefix)); got.Decision != DecisionAllow {
		t.Fatalf("the tapped call answered %s/%s", got.Decision, got.Rule)
	}
	if got := p.Authorize(runnerLine("t-m1", "s-2", "mkdir -p other/deeper")); got.Decision != DecisionAllow {
		t.Fatalf("`mkdir -p other/deeper` under a `mkdir` grant answered %s/%s", got.Decision, got.Rule)
	}
	for _, line := range []string{"touch b", "mkdir a && touch b"} {
		if got := p.Authorize(runnerLine("t-m1", "s-3", line)); got.Rule != RuleManualAsks {
			t.Errorf("%q rode the `mkdir` grant: %s/%s", line, got.Decision, got.Rule)
		}
	}
}

// A chat that read a shell asks a workspace edit once, and one chat grant answers both rules. The card is Manual's: the mode is
// what holds a workspace edit, so "this chat read something from outside" and its Start clean would tell the owner of an `ls` something
// untrue.
func TestATaintedManualChatAsksOnceAndOneGrantAnswersBoth(t *testing.T) {
	p := demoChat(t, ModeManual)
	if got := p.Authorize(runnerLine("t-turn-1", "s-ls", "ls")); got.Decision != DecisionAllow {
		t.Fatalf("`ls` in a tainted Manual chat answered %s/%s", got.Decision, got.Rule)
	}
	first := runnerLine("t-turn-1", "s-1", "mkdir notes")
	if held := p.Authorize(first); held.Rule != RuleManualAsks || held.ChatClass != CaseWorkspaceWrite ||
		!slices.Equal(held.ChatPrefixes, []string{"mkdir"}) {
		t.Fatalf("answered %s/%s offering %q %v; want manual-asks offering workspace edits and `mkdir`",
			held.Decision, held.Rule, held.ChatClass, held.ChatPrefixes)
	}
	if got := p.Authorize(signed(first, "914", ScopeChat)); got.Decision != DecisionAllow {
		t.Fatalf("the tapped call answered %s/%s", got.Decision, got.Rule)
	}
	if got := p.Authorize(runnerLine("t-turn-1", "s-2", "mkdir other")); got.Decision != DecisionAllow {
		t.Fatalf("the next edit answered %s/%s; one grant answers rule 8 and Manual", got.Decision, got.Rule)
	}
}

// in Manual a workspace edit after a page read is Manual's card too (Accept edits lets it through whatever was read), while a write
// that is no workspace edit keeps rule 8's card, which names the read, and Accept edits still asks it.
func TestManualSpeaksForAWorkspaceEditWhateverTheChatRead(t *testing.T) {
	for _, mode := range []string{ModeManual, ModeAcceptEdits} {
		p := manualChat(t, mode)
		recordTaint("t-m1", "web_fetch", "https://example.org/page", "")
		edit := p.Authorize(runnerLine("t-m1", "s-1", "mkdir notes"))
		if mode == ModeManual && (edit.Rule != RuleManualAsks || edit.ChatClass != CaseWorkspaceWrite) {
			t.Errorf("Manual: `mkdir notes` after a page read answered %s/%s offering %q; want manual-asks", edit.Decision, edit.Rule, edit.ChatClass)
		}
		if mode == ModeAcceptEdits && edit.Decision != DecisionAllow {
			t.Errorf("Accept edits: `mkdir notes` after a page read answered %s/%s", edit.Decision, edit.Rule)
		}
		if v := p.Preview(runnerLine("t-m1", "s-1", "mkdir notes")); v.Rule != edit.Rule {
			t.Errorf("%s: Preview names %s; the hold names %s", mode, v.Rule, edit.Rule)
		}
		if got := p.Authorize(runnerLine("t-m1", "s-2", "echo x > /tmp/out")); got.Decision != DecisionNeedApproval || got.Rule == RuleManualAsks {
			t.Errorf("%s: a write outside the workspace after a page read answered %s/%s; want a hold that is not Manual's", mode, got.Decision, got.Rule)
		}
	}
}

// "Allow workspace edits for this chat" covers file editors, never a program whose output lands in the workspace, and
// never a write to git's own files, which name programs the read-only `git status` runs.
func TestManualsEditsGrantNeverLetsAProgramThrough(t *testing.T) {
	p := manualChat(t, ModeManual)
	if got := p.Authorize(signed(runnerLine("t-m1", "s-1", "mkdir notes"), "921", ScopeChat)); got.Decision != DecisionAllow {
		t.Fatalf("the tapped call answered %s/%s", got.Decision, got.Rule)
	}
	for i, line := range []string{"echo hi > notes/a.md", "cat <<EOF > notes/b.md\nx\nEOF", "printf 'x\\n' >> notes/a.md", "touch notes/c.md",
		"cp notes/a.md notes/d.md", "tee notes/f.md < notes/a.md"} {
		if got := p.Authorize(runnerLine("t-m1", fmt.Sprintf("s-e%d", i), line)); got.Decision != DecisionAllow {
			t.Errorf("%q after the edits grant answered %s/%s: %s", line, got.Decision, got.Rule, got.Reason)
		}
	}
	for i, line := range []string{"npm test > log.txt", "mkdir -p out && make > out/log", "cd notes && npm run build > b.log", "sleep 1",
		"echo '[core]' >> .git/config",
		"cp notes/a.md .git/hooks/pre-commit", "echo '* diff=x' > .gitattributes", "mkdir -p .git/info",
		// a hand-made bare repository (HEAD, objects/, refs/) has no .git, and its config names the same programs.
		"printf '[diff]\\n\\texternal = ./x\\n' > notes/config", "echo 'ref: refs/heads/main' > notes/HEAD", "echo x > CONFIG",
		"mkdir -p notes/objects/info", "mkdir -p notes/refs/heads", "cp notes/a.md notes/hooks/post-checkout", "touch r/Refs/x"} {
		got := p.Authorize(runnerLine("t-m1", fmt.Sprintf("s-c%d", i), line))
		if got.Rule != RuleManualAsks || got.ChatClass != CaseCommand {
			t.Errorf("%q rode the edits grant: %s/%s offering %q", line, got.Decision, got.Rule, got.ChatClass)
		}
	}
}

// a grant covers only its own kind's commands. After "Allow deletes inside the workspace", a bare delete runs and a
// program beside it asks.
func TestManualsDeletesGrantCoversOnlyTheDeletes(t *testing.T) {
	p := manualChat(t, ModeManual)
	held := p.Authorize(runnerLine("t-m1", "s-1", "rm -rf build"))
	if held.Decision != DecisionNeedApproval || held.ChatClass != CaseWorkspaceDestroy {
		t.Fatalf("`rm -rf build` in Manual answered %s/%s offering %q", held.Decision, held.Rule, held.ChatClass)
	}
	if got := p.Authorize(signed(runnerLine("t-m1", "s-1", "rm -rf build"), "922", ScopeChat)); got.Decision != DecisionAllow {
		t.Fatalf("the tapped call answered %s/%s", got.Decision, got.Rule)
	}
	if got := p.Authorize(runnerLine("t-m1", "s-2", "rm -rf build")); got.Decision != DecisionAllow {
		t.Fatalf("the next delete under the deletes grant answered %s/%s", got.Decision, got.Rule)
	}
	for i, line := range []string{"rm -rf build && npm test", "rm -rf build; sleep 1", "rm -rf build && mkdir build"} {
		if got := p.Authorize(runnerLine("t-m1", fmt.Sprintf("s-3%d", i), line)); got.Rule != RuleManualAsks {
			t.Errorf("%q rode the deletes grant: %s/%s", line, got.Decision, got.Rule)
		}
	}
}

// A REPORT SAVED INTO ITS CHAT ASKS UNDER NO MODE. `save_report` writes the console's own report store, served only to the signed-in owner, so
// neither Manual nor a turn that read a page holds it: the page never leaves the machine.
func TestSaveReportAsksUnderNoMode(t *testing.T) {
	for _, mode := range []string{ModeManual, ModeAcceptEdits, ModeAuto} {
		p := manualChat(t, mode)
		RecordTaintForTest("t-m1", "web_fetch", "a page")
		got := p.Authorize(ToolCall{TraceID: "t-m1", SpanID: "s-r", Ns: "work", Tool: "save_report",
			ToolInput: map[string]any{"title": "Planets", "html": "<h1>Planets</h1><p>Jupiter is the largest.</p>"}})
		if got.Decision != DecisionAllow {
			t.Errorf("save_report under %s after a page read answered %s/%s: %s", mode, got.Decision, got.Rule, got.Reason)
		}
	}
}

// "Allow unread commands for this chat" answers a write nobody could place, never a placeable write the edits grant would refuse on
// the same line (git's own files, or outside the workspace).
func TestManualsUnreadCommandsGrantNeverCoversAPlaceableGitWrite(t *testing.T) {
	p := manualChat(t, ModeManual)
	const unplaced = "cd - && echo hi > out.txt" // `cd -` leaves the write's folder unknown
	held := p.Authorize(runnerLine("t-m1", "s-1", unplaced))
	if held.Decision != DecisionNeedApproval || held.ChatClass != CaseComputedTarget {
		t.Fatalf("%q in Manual answered %s/%s offering %q; want a card offering %q", unplaced, held.Decision, held.Rule, held.ChatClass, CaseComputedTarget)
	}
	if got := p.Authorize(signed(runnerLine("t-m1", "s-1", unplaced), "931", ScopeChat)); got.Decision != DecisionAllow {
		t.Fatalf("the tapped call answered %s/%s", got.Decision, got.Rule)
	}
	if got := p.Authorize(runnerLine("t-m1", "s-2", "cd - && echo hi > other.txt")); got.Decision != DecisionAllow {
		t.Fatalf("control: the next unplaceable write under the grant answered %s/%s", got.Decision, got.Rule)
	}
	for i, line := range []string{"echo '[core]' >> .git/config && " + unplaced, "echo '* diff=x' > .gitattributes; " + unplaced,
		"echo x > notes/config && " + unplaced, "mkdir -p notes/objects/info && " + unplaced, "cp a notes/hooks/post-checkout; " + unplaced} {
		got := p.Authorize(runnerLine("t-m1", fmt.Sprintf("s-g%d", i), line))
		if got.Decision != DecisionNeedApproval {
			t.Errorf("%q rode the unread-commands grant: %s/%s", line, got.Decision, got.Rule)
		}
	}
}
