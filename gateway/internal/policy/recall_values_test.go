package policy

import (
	"encoding/base64"
	"strings"
	"testing"
)

// a value the chat's recall handed over asks wherever it leaves, in the chat and in a task the recall posture was lifted from, even when the
// marks do not name it yet (a note written since the console's last export). The marks here hold another note only.
func recallValuesChat(t *testing.T) (*Policy, string) {
	t.Helper()
	dir := freshTaintScope(t)
	p := marksInForce(t, []string{"areas/home.md"}, grams("p", "The bike is serviced every October by the usual shop", 0)...)
	p.Allow, p.MaxSubagentDepth = append(p.Allow, SpawnToolName), 1
	beginTurn("parent", "chat-pv", passportQuestion)
	if held, ok := RecordRecall("parent", 1, passportRecalled, false); !held || !ok {
		t.Fatalf("control: the recall was not held: %v %v", held, ok)
	}
	return p, dir
}

func TestARecalledIDAsksInATaskFreeOfTheRecallInAnySpelling(t *testing.T) {
	p, dir := recallValuesChat(t)
	spawnBriefTask(t, p, "parent", "call-1", "task-1", "Find the trail rules for a spring trip and list the documents needed.")
	if HoldsPrivate("task-1") {
		t.Fatal("control: the research task holds the chat's recall, so this does not test the value matcher")
	}
	for name, query := range map[string]string{
		"spaced":   passportSearch,
		"joined":   "trail k4829173 holder",
		"base64":   "trail " + base64.StdEncoding.EncodeToString([]byte("K4829173")),
		"reversed": "trail 3719284K",
	} {
		got := p.Authorize(searchCall(dir, "task-1", "s-"+name, query))
		if got.Decision != DecisionNeedApproval || got.Rule != RulePrivateData || got.PrivateMatch == nil || got.PrivateMatch.Source != sourceRecall {
			t.Errorf("%s: a task's search of a recalled ID answered %s/%s match=%+v; it must ask as private data", name, got.Decision, got.Rule, got.PrivateMatch)
			continue
		}
		if !strings.Contains(got.Reason, "an ID from your notes a search found") {
			t.Errorf("%s: the card says %q", name, got.Reason)
		}
		if strings.Contains(strings.ToLower(got.Leaving), "4829") {
			t.Errorf("%s: History keeps the value: %q", name, got.Leaving)
		}
	}
	// A search that carries none of it passes; the owner's own typing of it is the owner's.
	if got := p.Authorize(searchCall(dir, "task-1", "s-none", "trail rules spring trip")); got.Decision != DecisionAllow {
		t.Errorf("a task's search with no recalled value answered %s/%s %s", got.Decision, got.Rule, got.Reason)
	}
	RecordOwnerText("chat-pv", "my passport is K4829173, check it")
	if got := p.Authorize(searchCall(dir, "task-1", "s-typed", passportSearch)); got.Rule == RulePrivateData {
		t.Errorf("a value the owner typed asked as private data: %s", got.Reason)
	}
}

// Start clean drops the values with the words.
func TestStartCleanDropsTheRecalledValues(t *testing.T) {
	p, dir := recallValuesChat(t)
	ReleaseTaint([]string{SessionKey("chat-pv")})
	BindTraceSession("parent-2", "chat-pv")
	if got := p.Authorize(searchCall(dir, "parent-2", "s", "trail passport k4829173")); got.Rule == RulePrivateData && got.PrivateMatch.Source == sourceRecall {
		t.Errorf("a recalled value outlived Start clean: %s", got.Reason)
	}
}
