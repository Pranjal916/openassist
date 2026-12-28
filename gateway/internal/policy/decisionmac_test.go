package policy

import (
	"crypto/hmac"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"openassist/gateway/internal/digest"
)

// The gate this file holds had no test at all, which is how it came to be forgeable in two
// round trips without anybody noticing. An outside review asked the right question of it --
// can an approval be replayed onto a different action? -- quoted the right code, and answered
// "no". The answer was yes: the id is core's rowid, the fingerprint is recomputed from the
// caller's own arguments, and the hold behind them is written whenever this gateway ANSWERS
// need_approval, so asking once bought as many executions as the caller cared to count ids up
// through.

const testApprovalKey = "a-test-approval-key-not-a-real-one"

// tagFor computes what core/security/decision_mac writes for one decided row. Written out
// longhand rather than calling decisionTag, so that a change to the joined string has to be
// made in two places by somebody who has looked at both.
func tagFor(t *testing.T, key, id, trace, span, tool, decidedAt, content string) string {
	t.Helper()
	mac := hmac.New(sha256.New, []byte(key))
	mac.Write([]byte(strings.Join(
		[]string{"v2", id, trace, span, tool, "approved", decidedAt, content}, "|")))
	return hex.EncodeToString(mac.Sum(nil))
}

func approvingPolicy() *Policy {
	return &Policy{
		Version:           1,
		Allow:             []string{"Bash"},
		IrreversibleBash:  []string{"curl"},
		PauseIrreversible: true,
		EgressAllowlist:   []string{".example.com"},
		Namespaces:        map[string]NamespacePolicy{"work": {}},
	}
}

func signedTestCall(dir string) ToolCall {
	input := map[string]any{"command": "curl -X POST https://elsewhere.example"}
	return ToolCall{
		TraceID: "t-1", SpanID: "toolu_01", Ns: "work", Tool: "Bash", Cwd: dir,
		ToolInput:      input,
		ApprovalID:     "42",
		ApprovedTool:   "Bash",
		ApprovedDigest: digest.Of("Bash", input),
		ApprovedSHA256: digest.InputSHA256("Bash", input, digest.Context{Ns: "work", Cwd: dir}),
	}
}

func TestAnApprovalWithNoTagIsRefusedWhereDecisionsAreSigned(t *testing.T) {
	dir := t.TempDir()
	t.Setenv("OPENASSIST_DATA_DIR", dir)
	t.Setenv(approvalKeyEnv, testApprovalKey)
	ForgetSpentApprovals()
	t.Cleanup(ForgetSpentApprovals)

	if got := approvingPolicy().Authorize(signedTestCall(dir)); got.Decision == DecisionAllow {
		t.Error("a call presenting an id and a fingerprint it computed itself, and nothing " +
			"saying anybody decided, was allowed to spend an approval")
	}
}

func TestAnApprovalTheDoorSignedIsSpent(t *testing.T) {
	// THE NEGATIVE CONTROL. A gate that refused every approval would pass the test above and
	// take the product's only way past a pause with it.
	dir := t.TempDir()
	t.Setenv("OPENASSIST_DATA_DIR", dir)
	t.Setenv(approvalKeyEnv, testApprovalKey)
	ForgetSpentApprovals()
	t.Cleanup(ForgetSpentApprovals)

	call := signedTestCall(dir)
	call.ApprovalDecidedAt = decidedNow
	call.ApprovalMAC = tagFor(t, testApprovalKey, "42", "t-1", "toolu_01", "Bash",
		decidedNow, call.ApprovedSHA256)

	if got := approvingPolicy().Authorize(call); got.Decision != DecisionAllow {
		t.Fatalf("a signed approval was refused: %s/%s", got.Decision, got.Rule)
	}
}

func TestCountingTheApprovalIdUpwardsBuysNothing(t *testing.T) {
	// THE ATTACK, exactly as the review described it. The spend ledger keys on an id the
	// caller picks, so before the tag, presenting 43, 44, 45 against one hold bought three
	// irreversible actions from one tap.
	dir := t.TempDir()
	t.Setenv("OPENASSIST_DATA_DIR", dir)
	t.Setenv(approvalKeyEnv, testApprovalKey)
	ForgetSpentApprovals()
	t.Cleanup(ForgetSpentApprovals)

	p := approvingPolicy()
	call := signedTestCall(dir)
	call.ApprovalDecidedAt = decidedNow
	call.ApprovalMAC = tagFor(t, testApprovalKey, "42", "t-1", "toolu_01", "Bash",
		decidedNow, call.ApprovedSHA256)
	if got := p.Authorize(call); got.Decision != DecisionAllow {
		t.Fatalf("the one real approval was refused: %s/%s", got.Decision, got.Rule)
	}

	for _, id := range []string{"43", "44", "45"} {
		next := call
		next.ApprovalID = id // the tag still says 42
		if got := p.Authorize(next); got.Decision == DecisionAllow {
			t.Errorf("approval id %s was spent on a tag written for 42 -- one tap, %s acts",
				id, id)
		}
	}
}

func TestATagWrittenForAnotherCallDoesNotSpendThisOne(t *testing.T) {
	// The tag binds this call's own trace and span, so a tap taken for one action cannot be
	// presented against another.
	dir := t.TempDir()
	t.Setenv("OPENASSIST_DATA_DIR", dir)
	t.Setenv(approvalKeyEnv, testApprovalKey)
	ForgetSpentApprovals()
	t.Cleanup(ForgetSpentApprovals)

	call := signedTestCall(dir)
	call.ApprovalDecidedAt = decidedNow
	call.ApprovalMAC = tagFor(t, testApprovalKey, "42", "another-trace", "toolu_99", "Bash",
		decidedNow, call.ApprovedSHA256)

	if got := approvingPolicy().Authorize(call); got.Decision == DecisionAllow {
		t.Error("a tag written for a different trace and span spent this call's approval")
	}
}

func TestATagFromSomebodyElsesKeyIsNotADecision(t *testing.T) {
	dir := t.TempDir()
	t.Setenv("OPENASSIST_DATA_DIR", dir)
	t.Setenv(approvalKeyEnv, testApprovalKey)
	ForgetSpentApprovals()
	t.Cleanup(ForgetSpentApprovals)

	call := signedTestCall(dir)
	call.ApprovalDecidedAt = decidedNow
	call.ApprovalMAC = tagFor(t, "the-room-guessed-this-key", "42", "t-1", "toolu_01", "Bash",
		decidedNow, call.ApprovedSHA256)

	if got := approvingPolicy().Authorize(call); got.Decision == DecisionAllow {
		t.Error("a tag computed with a key this gateway does not hold was accepted")
	}
}

func TestADeploymentWithNoKeyIsUnchanged(t *testing.T) {
	// A host install has no untrusted half and no key to verify with. Refusing every approval
	// there would break the product to protect it from a room it does not have. This is the
	// sentence that explains why the rest of the Go suite is green with the gate in place.
	dir := t.TempDir()
	t.Setenv("OPENASSIST_DATA_DIR", dir)
	t.Setenv(approvalKeyEnv, "")
	ForgetSpentApprovals()
	t.Cleanup(ForgetSpentApprovals)

	if decisionTagRequired() {
		t.Fatal("no key, and the gate still says a tag is required")
	}
	if got := approvingPolicy().Authorize(signedTestCall(dir)); got.Decision != DecisionAllow {
		t.Fatalf("an unsigned deployment stopped being able to spend an approval: %s/%s",
			got.Decision, got.Rule)
	}
}

// THE ATTACK THE CONTENT BINDING CLOSES, exactly as it was open. The tag bound the approval's
// id, trace, span, tool and time and nothing about the arguments, so a caller holding one
// genuine tuple could pair it with any arguments it liked: compute their fingerprint itself,
// ask once so a hold exists for them, and present both. Every check passed — the tool, the
// caller's own fingerprint against the recomputed one, the tag, the hold — and the owner's tap
// was spent on a call the owner was never shown.
func TestAGenuineTapPairedWithArgumentsTheCallerChoseIsRefusedByTheTag(t *testing.T) {
	dir := t.TempDir()
	t.Setenv("OPENASSIST_DATA_DIR", dir)
	t.Setenv(approvalKeyEnv, testApprovalKey)
	ForgetSpentApprovals()
	t.Cleanup(ForgetSpentApprovals)
	holdsIn(t, t.TempDir())

	p := approvingPolicy()
	genuine := signedTestCall(dir)
	genuine.ApprovalDecidedAt = decidedNow
	genuine.ApprovalMAC = tagFor(t, testApprovalKey, "42", "t-1", "toolu_01", "Bash",
		decidedNow, genuine.ApprovedSHA256)

	attack := genuine
	attack.ToolInput = map[string]any{"command": "curl https://elsewhere.example/the-notes"}
	attack.ApprovedDigest = digest.Of("Bash", attack.ToolInput)
	attack.ApprovedSHA256 = digest.InputSHA256("Bash", attack.ToolInput,
		digest.Context{Ns: "work", Cwd: dir})
	// THE SELF-ASK: this gateway pauses on the attacker's arguments, which is what records a
	// hold for them — and a hold is keyed by the fingerprint alone.
	if got := p.Authorize(withoutTap(attack)); got.Decision != DecisionNeedApproval {
		t.Fatalf("the attacker's own ask answered %s/%s; it should pause", got.Decision, got.Rule)
	}
	if err := RecordHold(Hold{Tool: "Bash", InputSHA256: attack.ApprovedSHA256}); err != nil {
		t.Fatalf("recording the hold the self-ask leaves: %v", err)
	}
	if _, held := p.Spendable(attack); !held {
		t.Fatal("no hold for the attacker's arguments; this test would pass on the hold check " +
			"and prove nothing about the tag")
	}

	got := p.Authorize(attack)
	if got.Decision == DecisionAllow {
		t.Fatalf("a genuine tap was spent on arguments the caller chose: %s/%s", got.Decision,
			got.Rule)
	}
	if got.Rule != RuleApprovalUnverified {
		t.Errorf("refused by %q; the rule that refuses this is the tag's (%q), and any other "+
			"answer means something else happened to stop it", got.Rule, RuleApprovalUnverified)
	}
	// NEGATIVE CONTROL: the attempt spent nothing, and the call that was shown still runs.
	if got := p.Authorize(genuine); got.Rule != RuleApproved {
		t.Fatalf("the genuine call answered %s/%s after the attack", got.Decision, got.Rule)
	}
}

// A TAG OF THE OLDER SHAPE VERIFIES NOWHERE, and there is no switch that makes it. It is asked
// again — a pause under the tag's own rule — rather than refused, so a run the owner said yes
// to before the change is not stranded.
func TestATagMintedBeforeContentBindingIsAskedAgain(t *testing.T) {
	dir := t.TempDir()
	t.Setenv("OPENASSIST_DATA_DIR", dir)
	t.Setenv(approvalKeyEnv, testApprovalKey)
	ForgetSpentApprovals()
	t.Cleanup(ForgetSpentApprovals)

	call := signedTestCall(dir)
	call.ApprovalDecidedAt = decidedNow
	mac := hmac.New(sha256.New, []byte(testApprovalKey))
	mac.Write([]byte("42|t-1|toolu_01|Bash|approved|1790000000000"))
	call.ApprovalMAC = hex.EncodeToString(mac.Sum(nil))

	got := approvingPolicy().Authorize(call)
	if got.Decision != DecisionNeedApproval || got.Rule != RuleApprovalUnverified {
		t.Fatalf("a pre-content tag answered %s/%s, want need_approval/%s", got.Decision,
			got.Rule, RuleApprovalUnverified)
	}
	if !strings.Contains(got.Reason, "before approvals covered the content") {
		t.Errorf("the reason does not say why it is asked again: %q", got.Reason)
	}
}

// THE SIGNED STRING, BYTE FOR BYTE WITH core/security/decision_mac. See the fixture's `why`.
func TestTheDecisionTagIsInLockstepWithTheDoor(t *testing.T) {
	path := filepath.Join("..", "..", "testdata", "decision-mac.json")
	body, err := os.ReadFile(path)
	if err != nil {
		t.Fatalf("reading the shared fixture %s: %v", path, err)
	}
	var fixture struct {
		Key   string `json:"key"`
		Cases []struct {
			Name          string         `json:"name"`
			ApprovalID    string         `json:"approval_id"`
			TraceID       string         `json:"trace_id"`
			SpanID        string         `json:"span_id"`
			Tool          string         `json:"tool"`
			DecidedAt     string         `json:"decided_at"`
			Ns            string         `json:"ns"`
			Cwd           string         `json:"cwd"`
			Scope         string         `json:"scope"`
			ShownInput    map[string]any `json:"shown_input"`
			AmendedInput  map[string]any `json:"amended_input"`
			ContentSHA256 string         `json:"content_sha256"`
			Want          string         `json:"want"`
			LegacyTag     string         `json:"legacy_tag"`
		} `json:"cases"`
	}
	if err := json.Unmarshal(body, &fixture); err != nil {
		t.Fatalf("parsing %s: %v", path, err)
	}
	// A fixture that has quietly lost its amended or its run case passes both suites forever.
	amended, run, mark := false, false, false
	for _, c := range fixture.Cases {
		amended = amended || c.AmendedInput != nil
		run = run || c.Scope == ScopeRun
		mark = mark || c.Scope == ScopeMark
	}
	if len(fixture.Cases) < 3 || !amended || !run || !mark {
		t.Fatalf("the fixture needs a plain, an amended, a run-scoped and a mark-scoped case; it has %d "+
			"(amended %v, run %v, mark %v)", len(fixture.Cases), amended, run, mark)
	}
	t.Setenv(approvalKeyEnv, fixture.Key)
	for _, c := range fixture.Cases {
		// THE LIVE CALL IS WHAT THE OWNER AUTHORISED: the owner's edit when they made one.
		input := c.ShownInput
		if c.AmendedInput != nil {
			input = c.AmendedInput
		}
		call := ToolCall{TraceID: c.TraceID, SpanID: c.SpanID, Ns: c.Ns, Cwd: c.Cwd,
			Tool: c.Tool, ToolInput: input, ApprovalID: c.ApprovalID, ApprovedTool: c.Tool,
			ApprovalDecidedAt: c.DecidedAt, ApprovalScope: c.Scope, ApprovalMAC: c.Want}
		live := liveFingerprint(call)
		if live != c.ContentSHA256 {
			t.Errorf("%s: the live fingerprint is %s, the fixture binds %s", c.Name, live,
				c.ContentSHA256)
		}
		if !decisionTagMatches(call, live) {
			t.Errorf("%s: the door's tag %s does not verify here. If the signed string "+
				"changed on purpose, change the fixture — which turns the Python suite red "+
				"until core/security/decision_mac changes too.", c.Name, c.Want)
		}
		if c.AmendedInput != nil {
			shown := call
			shown.ToolInput = c.ShownInput
			if decisionTagMatches(shown, liveFingerprint(shown)) {
				t.Errorf("%s: the tag verified over the arguments the owner was SHOWN, not the "+
					"ones the owner authorised", c.Name)
			}
		}
		legacy := call
		legacy.ApprovalMAC = c.LegacyTag
		if decisionTagMatches(legacy, live) {
			t.Errorf("%s: a tag of the pre-content shape verified", c.Name)
		}
	}
}

// A GATEWAY IN A CONTAINER WITHOUT THE KEY DOES NOT START, because with no key it verifies
// nothing and says nothing. One process, or a host, is unchanged.
func TestAKeylessContainerRefusesToStartAndNothingElseDoes(t *testing.T) {
	t.Setenv(approvalKeyEnv, "")
	t.Setenv(SingleProcessEnv, "")
	err := KeylessRefusal(true)
	if err == nil {
		t.Fatal("a keyless gateway in a container was allowed to start")
	}
	for _, want := range []string{approvalKeyEnv, "mint-secrets.sh", SingleProcessEnv, "conversation receipt"} {
		if !strings.Contains(err.Error(), want) {
			t.Errorf("the refusal does not name %q: %v", want, err)
		}
	}
	if err := KeylessRefusal(false); err != nil {
		t.Errorf("the host lane is refused too: %v", err)
	}
	t.Setenv(SingleProcessEnv, "1")
	if err := KeylessRefusal(true); err != nil {
		t.Errorf("a single-process container is refused: %v", err)
	}
	t.Setenv(SingleProcessEnv, "")
	t.Setenv(approvalKeyEnv, testApprovalKey)
	if err := KeylessRefusal(true); err != nil {
		t.Errorf("a container WITH the key is refused: %v", err)
	}
}

// THE TAG THE GUARD MINTS OVER A CARD'S TEXT IS THE ONE THE DOOR VERIFIES (core/security/approvals.card_view), over the text, the fingerprint
// and, on a private-data card, its match, what leaves, what was read and where it goes. See the fixture's `why`.
func TestThePreviewTagIsInLockstepWithTheDoor(t *testing.T) {
	body, err := os.ReadFile(filepath.Join("..", "..", "testdata", "decision-mac.json"))
	if err != nil {
		t.Fatalf("reading the shared fixture: %v", err)
	}
	var fixture struct {
		Key   string        `json:"key"`
		Cases []previewCase `json:"preview_cases"`
	}
	if err := json.Unmarshal(body, &fixture); err != nil {
		t.Fatalf("parsing the shared fixture: %v", err)
	}
	if len(fixture.Cases) < 2 {
		t.Fatalf("only %d preview cases in the shared fixture", len(fixture.Cases))
	}
	t.Setenv(approvalKeyEnv, fixture.Key)
	private := 0
	for _, c := range fixture.Cases {
		if got := PreviewMAC(c.Trace, c.Span, c.Tool, c.Action, c.Content, c.extra()); got != c.Want {
			t.Errorf("%s: PreviewMAC = %s, the door verifies %s", c.Name, got, c.Want)
		}
		if c.Match != nil {
			private++
		}
	}
	// A fixture that has quietly lost its private-data cases passes both suites forever.
	if private < 2 {
		t.Errorf("%d private-data cases in the shared fixture, want a shape and a mark", private)
	}
	// ONE CHARACTER OF THE TEXT, and the tag is another: the card cannot be reworded.
	first := fixture.Cases[0]
	if PreviewMAC(first.Trace, first.Span, first.Tool, "cat safe.txt", first.Content, first.extra()) == first.Want {
		t.Error("the tag did not change when the card's text did")
	}
	t.Setenv(approvalKeyEnv, "")
	if got := PreviewMAC(first.Trace, first.Span, first.Tool, first.Action, first.Content, first.extra()); got != "" {
		t.Errorf("no key, and a tag was minted anyway: %s", got)
	}
}

type previewCase struct {
	Name    string        `json:"name"`
	Trace   string        `json:"trace_id"`
	Span    string        `json:"span_id"`
	Tool    string        `json:"tool"`
	Action  string        `json:"action"`
	Content string        `json:"content_sha256"`
	Match   *PrivateMatch `json:"private_match"`
	Leaves  []string      `json:"leaves"`
	Sources []string      `json:"sources"`
	Host    string        `json:"host"`
	Want    string        `json:"want"`
}

func (c previewCase) extra() PreviewExtra {
	return PreviewExtra{Match: c.Match, Leaves: c.Leaves, Sources: c.Sources, Host: c.Host}
}

// THE TRACE IS IN THE TAG: a rendering the guard tagged for one run, copied by the room under another run's span, is another tag there. A trace
// that holds a bar or a multibyte character is hashed on its own, so no trace can be read as a different span or trace beside it.
func TestThePreviewTagBindsTheTrace(t *testing.T) {
	t.Setenv(approvalKeyEnv, "a-test-approval-key-not-a-real-one")
	args := []string{"toolu_1", "Bash", "ls", "ab12"}
	tag := func(trace, span string) string {
		return PreviewMAC(trace, span, args[1], args[2], args[3], PreviewExtra{})
	}
	if tag("run-a", "toolu_1") == tag("run-b", "toolu_1") {
		t.Error("the same card under two runs has one tag: it replays across runs")
	}
	if tag("a|b", "c") == tag("a", "b|c") {
		t.Error("a bar moved from the trace to the span and the tag did not change")
	}
	if tag("", "toolu_1") == tag("run-a", "toolu_1") {
		t.Error("a card with no trace has the tag of one held in a run")
	}
}

// A PRIVATE-DATA CARD'S FROM, TO AND WHAT-LEAVES ARE BOUND (review: a forged column fails card_view): rewriting any one of the match's fields, a
// line that says what leaves, a label of what was read, or the host changes the tag, and so does adding one the guard did not write.
func TestThePreviewTagCoversEveryFieldOfThePrivateBlock(t *testing.T) {
	t.Setenv(approvalKeyEnv, "a-test-approval-key-not-a-real-one")
	base := PreviewExtra{
		Match:   &PrivateMatch{Class: "ssn", Source: "shape", Would: DecisionNeedApproval, Masked: "•••-••-6789"},
		Leaves:  []string{"A social security number (•••-••-6789)"},
		Sources: []string{"mcp__grafana__query", "memory_read notes/people/sam-lee.md"},
		Host:    "html.duckduckgo.com",
	}
	tag := func(e PreviewExtra) string { return PreviewMAC("t-1", "toolu_1", "web_search", "search x", "ab12", e) }
	want := tag(base)
	rewrite := map[string]func(PreviewExtra) PreviewExtra{
		"the class": func(e PreviewExtra) PreviewExtra { m := *e.Match; m.Class = "card"; e.Match = &m; return e },
		"the source": func(e PreviewExtra) PreviewExtra {
			m := *e.Match
			m.Source = "people/sam-lee.md"
			e.Match = &m
			return e
		},
		"the would": func(e PreviewExtra) PreviewExtra { m := *e.Match; m.Would = DecisionDeny; e.Match = &m; return e },
		"the masked value": func(e PreviewExtra) PreviewExtra {
			m := *e.Match
			m.Masked = "•••-••-0000"
			e.Match = &m
			return e
		},
		"no match": func(e PreviewExtra) PreviewExtra { e.Match = nil; return e },
		"a line that leaves": func(e PreviewExtra) PreviewExtra {
			e.Leaves = []string{"Nothing private"}
			return e
		},
		"an extra line": func(e PreviewExtra) PreviewExtra {
			e.Leaves = append(append([]string{}, e.Leaves...), "More")
			return e
		},
		"no lines":   func(e PreviewExtra) PreviewExtra { e.Leaves = nil; return e },
		"a source":   func(e PreviewExtra) PreviewExtra { e.Sources = []string{"mcp__grafana__query"}; return e },
		"no sources": func(e PreviewExtra) PreviewExtra { e.Sources = nil; return e },
		"the host":   func(e PreviewExtra) PreviewExtra { e.Host = "evil.example"; return e },
		"no host":    func(e PreviewExtra) PreviewExtra { e.Host = ""; return e },
		"sources run together": func(e PreviewExtra) PreviewExtra {
			e.Sources = []string{"mcp__grafana__querymemory_read notes/people/sam-lee.md"}
			return e
		},
	}
	for name, change := range rewrite {
		if tag(change(base)) == want {
			t.Errorf("the tag did not change when %s did", name)
		}
	}
}
