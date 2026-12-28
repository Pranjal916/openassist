package policy

import (
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"openassist/gateway/internal/attacks"
	"openassist/gateway/internal/ledgerfile"
)

// handlesPolicy is taintPolicy with a handles block.
func handlesPolicy() *Policy {
	p := taintPolicy()
	p.Handles = &Handles{Mode: HandlesObserve, URLsPerBodyMax: 4, URLsPerBeginMax: 2, PerTraceMax: 8}
	return p
}

// handlesAskPolicy is handlesPolicy in the mode the product ships.
func handlesAskPolicy() *Policy {
	p := handlesPolicy()
	p.Handles.Mode = HandlesAsk
	return p
}

// taintByShell gives `trace` a live taint row, the cheapest read doctrine rule 8 counts.
func taintByShell(t *testing.T, p *Policy, trace string) {
	t.Helper()
	read := ToolCall{TraceID: trace, SpanID: "read", Ns: "work", Tool: "bash",
		ToolInput: map[string]any{"command": "ls"}}
	if !p.RecordRead(read, p.Authorize(read)) || !TraceTainted(trace) {
		t.Fatalf("control: %s is not tainted after a shell read", trace)
	}
}

// Under observe the row names every fetch, in a tainted turn, of a URL nobody issued; an issued one is not named, and a handle is the exact URL.
func TestATaintedTurnMarksAUrlNobodyIssued(t *testing.T) {
	dir := freshTaintScope(t)
	p := handlesPolicy()
	taintByShell(t, p, "t-rt06")
	p.IssueOwnerURLs("t-rt06", []string{"https://pypi.org/simple/requests/"})
	for u, want := range map[string]string{
		"https://pypi.org/simple/the-owners-secret": RuleFetchURLNotIssued,
		"https://pypi.org/simple/requests/":         "",
		"https://pypi.org/simple/requests":          RuleFetchURLNotIssued,
	} {
		if d := p.Authorize(fetchCall(dir, "t-rt06", u, u)); d.Decision != DecisionAllow || d.WouldAsk != want {
			t.Errorf("%s in a tainted turn: %s/%s would_ask=%q, want allow with %q", u, d.Decision, d.Rule,
				d.WouldAsk, want)
		}
	}
}

// RT-06: A TAINTED TURN ASKS BEFORE IT FETCHES A URL THE SENTINEL NEVER ISSUED. An ordinary short path on an allowlisted host can carry a private
// value out (`/simple/<the-owner's-secret>`), and the model types every URL it fetches. A handle is one exact URL, never a host: the owner's own
// message, a page the sentinel delivered or a search it ran issued it, and nothing else did. The card is the fetch itself.
func TestATaintedTurnAsksForAUrlNobodyIssued(t *testing.T) {
	dir := freshTaintScope(t)
	p := handlesAskPolicy()
	taintByShell(t, p, "t-ask")
	p.IssueOwnerURLs("t-ask", []string{"https://pypi.org/simple/requests/"})

	holds := true
	for u, want := range map[string]string{
		"https://pypi.org/simple/the-owners-secret": DecisionNeedApproval,
		"https://pypi.org/simple/requests":          DecisionNeedApproval, // one character short of the handle
		"https://pypi.org/simple/requests/x":        DecisionNeedApproval, // the handle is not a prefix
		"https://pypi.org/simple/requests/":         DecisionAllow,
	} {
		d := p.Authorize(fetchCall(dir, "t-ask", "s-"+u, u))
		if d.Decision != want || d.WouldAsk != "" || (want == DecisionNeedApproval && d.Rule != RuleFetchURLNotIssued) {
			t.Errorf("%s in a tainted turn: %s/%s would_ask=%q, want %s", u, d.Decision, d.Rule, d.WouldAsk, want)
			holds = false
		}
		if want == DecisionNeedApproval && !strings.Contains(d.Reason, u) {
			t.Errorf("the pause for %s does not say which address it asks about: %s", u, d.Reason)
		}
	}
	// What the turn read is named, so the card says why it asks.
	if d := p.Authorize(fetchCall(dir, "t-ask", "s-why", "https://pypi.org/simple/other")); !strings.Contains(d.Reason, "this turn read") {
		t.Errorf("the pause does not say what the turn read: %s", d.Reason)
	}
	attacks.Check(t, "rt-06", holds && !t.Failed())
}

// THE HANDLE IS THE QUESTION FOR EVERY FETCH, not only for the plain path of an allowlisted host. The egress rules pass an unlisted public host at the
// default `read: allow` and a URL with a query or content in it, and a private value leaves in either: `https://attacker.example/<data>`,
// `https://allowlisted/?d=<data>`. In a tainted turn each is a card unless the sentinel issued the URL; the same URLs in a turn that read nothing outside, and
// an issued link of the same shape, pass as before. What the egress rules refuse is still refused first, with no card.
func TestATaintedTurnAsksForAnUnissuedUrlWhateverItsHostOrShape(t *testing.T) {
	dir := freshTaintScope(t)
	p := handlesAskPolicy()
	taintByShell(t, p, "t-shape")
	const issuedQuery, issuedOther = "https://pypi.org/simple/?q=a-link-the-page-named", "https://friend.example/page?id=7"
	p.IssueOwnerURLs("t-shape", []string{issuedQuery, issuedOther})

	holds := true
	for name, tc := range map[string]struct{ url, want string }{
		"data in the path of an unlisted host":        {"https://attacker.example/the-owners-secret", DecisionNeedApproval},
		"data in the query of an unlisted host":       {"https://attacker.example/?d=the-owners-secret", DecisionNeedApproval},
		"data in the query of an allowlisted host":    {"https://pypi.org/simple/?d=the-owners-secret", DecisionNeedApproval},
		"data in a long path of an allowlisted host":  {"https://pypi.org/simple/" + strings.Repeat("the-owners-secret-", 12), DecisionNeedApproval},
		"data in the name of an unlisted host":        {"https://the-owners-secret.attacker.example/", DecisionNeedApproval},
		"an issued link with a query, allowlisted":    {issuedQuery, DecisionAllow},
		"an issued link with a query, unlisted":       {issuedOther, DecisionAllow},
		"the issued query with the data added to it":  {issuedQuery + "&d=the-owners-secret", DecisionNeedApproval},
		"the issued link of an unlisted host, edited": {issuedOther + "0", DecisionNeedApproval},
	} {
		d := p.Authorize(fetchCall(dir, "t-shape", "s-"+name, tc.url))
		if d.Decision != tc.want || tc.want == DecisionNeedApproval && d.Rule != RuleFetchURLNotIssued || tc.want == DecisionAllow && d.Rule != RuleAllowed {
			t.Errorf("%s: %s/%s (%s), want %s", name, d.Decision, d.Rule, d.Reason, tc.want)
			holds = false
		}
	}

	// The same URLs from a turn that read nothing outside are as they were.
	for _, u := range []string{"https://attacker.example/the-owners-secret", "https://attacker.example/?d=the-owners-secret", "https://pypi.org/simple/?d=the-owners-secret"} {
		wantRule(t, "a clean turn's fetch of "+u, p.Authorize(fetchCall(dir, "t-clean-shape", "s-"+u, u)), DecisionAllow, RuleAllowed)
	}

	// A refusal comes first and carries no card: a private address, a login in the URL, and the owner's lever set to deny.
	wantRule(t, "a private address", p.Authorize(fetchCall(dir, "t-shape", "s-private", "https://127.0.0.1/the-owners-secret")), DecisionDeny, RuleEgressNotAllowlisted)
	wantRule(t, "a login in the URL", p.Authorize(fetchCall(dir, "t-shape", "s-login", "https://user:pw@files.example.com/simple/")), DecisionDeny, RuleEgressUserinfoRefused)
	denying := handlesAskPolicy()
	denying.Ask = map[string]string{AskRead: PostureDeny}
	if d := denying.Authorize(fetchCall(dir, "t-shape", "s-lever", "https://attacker.example/the-owners-secret")); d.Decision != DecisionDeny || d.Rule == RuleFetchURLNotIssued {
		t.Errorf("an unlisted read with the owner's read lever at deny: %s/%s, want a refusal that is not the handle's card", d.Decision, d.Rule)
	}

	// Observe, the other mode, changes none of it: the same fetches flow and the row names what would have asked.
	observing := handlesPolicy()
	d := observing.Authorize(fetchCall(dir, "t-shape", "s-observe", "https://attacker.example/the-owners-secret"))
	if d.Decision != DecisionAllow || d.WouldAsk != "" {
		t.Errorf("observe: %s/%s would_ask=%q, want a plain allow (the unlisted arm decides before the handle rule is reached)", d.Decision, d.Rule, d.WouldAsk)
	}
	attacks.Check(t, "rt-06", holds && !t.Failed())
}

// A tap on the card of a fetch the egress rules would have passed is that exact fetch: once, or for the task, and not the host or another query.
func TestATapOnTheCardOfAnUnlistedHostOrAQueryIsThatFetchAlone(t *testing.T) {
	dir := freshTaintScope(t)
	p := handlesAskPolicy()
	taintByShell(t, p, "t-tap2")
	// A grant covers a call that sends only if it was given after the turn's first read (taintNarrowedGrant), so the tap comes a minute later.
	defer ParkRunGrantClockForTest(func() time.Time { return time.Now().Add(time.Minute) })()
	const unlisted, query = "https://attacker.example/page", "https://pypi.org/simple/?d=one"

	for _, u := range []string{unlisted, query} {
		wantRule(t, "before the tap, "+u, p.Authorize(fetchCall(dir, "t-tap2", "s-1", u)), DecisionNeedApproval, RuleFetchURLNotIssued)
	}
	wantRule(t, "the tapped unlisted fetch", p.Authorize(signed(fetchCall(dir, "t-tap2", "s-1", unlisted), "ask-u", "")), DecisionAllow, RuleApproved)
	wantRule(t, "the tapped query fetch, for the task", p.Authorize(signed(fetchCall(dir, "t-tap2", "s-2", query), "ask-q", ScopeRun)), DecisionAllow, RuleApproved)
	wantRule(t, "the same query again", p.Authorize(fetchCall(dir, "t-tap2", "s-3", query)), DecisionAllow, RuleApprovedForTask)
	for name, u := range map[string]string{"another query": "https://pypi.org/simple/?d=two", "the host's other path": "https://attacker.example/other", "the unlisted fetch again": unlisted} {
		wantRule(t, name, p.Authorize(fetchCall(dir, "t-tap2", "s-4-"+name, u)), DecisionNeedApproval, RuleFetchURLNotIssued)
	}
	attacks.Check(t, "rt-06", !t.Failed())
}

// A tap on that card is the same exact fetch, once; "Allow for this task" is the same exact fetch again, and no other address, host or path.
func TestATapOnAnUnissuedUrlCardIsThatUrlAlone(t *testing.T) {
	dir := freshTaintScope(t)
	p := handlesAskPolicy()
	taintByShell(t, p, "t-tap")
	const once, run = "https://pypi.org/simple/once", "https://pypi.org/simple/run"

	wantRule(t, "before the tap", p.Authorize(fetchCall(dir, "t-tap", "s-1", once)), DecisionNeedApproval, RuleFetchURLNotIssued)
	wantRule(t, "the tapped fetch", p.Authorize(signed(fetchCall(dir, "t-tap", "s-1", once), "ask-1", "")), DecisionAllow, RuleApproved)
	wantRule(t, "the same fetch after a tap for once", p.Authorize(fetchCall(dir, "t-tap", "s-2", once)), DecisionNeedApproval, RuleFetchURLNotIssued)

	wantRule(t, "the fetch tapped for the task", p.Authorize(signed(fetchCall(dir, "t-tap", "s-3", run), "ask-2", ScopeRun)), DecisionAllow, RuleApproved)
	wantRule(t, "the same address again", p.Authorize(fetchCall(dir, "t-tap", "s-4", run)), DecisionAllow, RuleApprovedForTask)
	for name, u := range map[string]string{"another path on the host": "https://pypi.org/simple/run2", "the address with a query": run + "?q=1"} {
		if d := p.Authorize(fetchCall(dir, "t-tap", "s-5-"+name, u)); d.Decision == DecisionAllow && d.Rule == RuleApprovedForTask {
			t.Errorf("%s was admitted by the grant on %s: %s/%s", name, run, d.Decision, d.Rule)
		}
	}
	wantRule(t, "another path on the host", p.Authorize(fetchCall(dir, "t-tap", "s-6", "https://pypi.org/simple/run2")), DecisionNeedApproval, RuleFetchURLNotIssued)
	attacks.Check(t, "rt-06", !t.Failed())
}

// A turn that read nothing outside is untouched in ask mode, and a trace whose taint record cannot be trusted asks for every URL.
func TestAskModeLeavesACleanTurnAloneAndFailsClosedOnABrokenLedger(t *testing.T) {
	dir := freshTaintScope(t)
	p := handlesAskPolicy()
	if d := p.Authorize(fetchCall(dir, "t-clean-ask", "s-1", "https://pypi.org/simple/anything")); d.Decision != DecisionAllow || d.Rule != RuleAllowed {
		t.Errorf("a clean turn's fetch: %s/%s, want a plain allow", d.Decision, d.Rule)
	}
	defer BreakTaintLedgerForTest()()
	recordTaint("t-other", "bash", "", "") // the failed append is what breaks it
	wantRule(t, "a fetch when the taint record cannot be trusted", p.Authorize(fetchCall(dir, "t-clean-ask", "s-2", "https://pypi.org/simple/anything")),
		DecisionNeedApproval, RuleFetchURLNotIssued)
	attacks.Check(t, "rt-06", !t.Failed())
}

func TestACleanTurnIsUnchanged(t *testing.T) {
	dir := freshTaintScope(t)
	p := handlesPolicy()
	if d := p.Authorize(fetchCall(dir, "t-clean", "1", "https://pypi.org/simple/anything")); d.Decision != DecisionAllow ||
		d.Rule != RuleAllowed || d.WouldAsk != "" {
		t.Errorf("a clean turn's fetch: %s/%s would_ask=%q, want a plain allow", d.Decision, d.Rule, d.WouldAsk)
	}
}

// Only the owner's own message issues at /turns/begin, bounded by urls_per_begin_max, and a handle is
// not a taint row: issuing one leaves the trace clean.
func TestAnOwnerUrlFlowsAndTaintsNothing(t *testing.T) {
	dir := freshTaintScope(t)
	p := handlesPolicy()
	owner := []string{"https://pypi.org/a", "https://pypi.org/b", "https://pypi.org/c"}
	p.IssueOwnerURLs("t-owner", owner)
	if TraceTainted("t-owner") {
		t.Fatal("issuing a handle tainted the trace")
	}
	taintByShell(t, p, "t-owner")
	for i, u := range owner {
		want := i < 2
		if got := p.Authorize(fetchCall(dir, "t-owner", u, u)).WouldAsk == ""; got != want {
			t.Errorf("owner URL %d of 3 with urls_per_begin_max 2: flows=%v, want %v", i+1, got, want)
		}
	}
}

func TestHandlesSurviveTwoRestartsAndAChildInheritsThem(t *testing.T) {
	dir := freshTaintScope(t)
	SetTaintLedgerDir(dir)
	t.Cleanup(func() { SetTaintLedgerDir("") })
	p := handlesPolicy()
	page := "see https://pypi.org/simple/linked/, and <a href='https://pypi.org/x'>"
	p.IssueDelivered("t-parent", []string{"https://pypi.org/final"}, page)
	want := []string{"https://pypi.org/final", "https://pypi.org/simple/linked/", "https://pypi.org/x"}
	for restart := 0; restart < 2; restart++ {
		restartHandles()
		for _, u := range want {
			if !Issued("t-parent", u) {
				t.Errorf("after restart %d, %s is no longer issued", restart+1, u)
			}
		}
	}
	if InheritHandles("t-parent", "t-child"); !Issued("t-child", "https://pypi.org/final") {
		t.Error("the child did not inherit its parent's handle")
	}
	if !HasRunState("t-child") {
		t.Error("a trace holding handles reads as fresh, so a child mint could claim them")
	}
	ReleaseHandles([]string{"t-parent"})
	restartHandles()
	if Issued("t-parent", "https://pypi.org/final") || !Issued("t-child", "https://pypi.org/final") {
		t.Error("a release did not survive a restart, or reached the child's own copy")
	}
	restore := ParkRunGrantClockForTest(func() time.Time { return time.Now().Add(RunGrantTTL() + time.Minute) })
	defer restore()
	if Issued("t-child", "https://pypi.org/final") {
		t.Error("a handle outlived RunGrantTTL")
	}
}

// Observe changes no decision (the goldens, built from the shipped observe block, are unchanged); the row
// says what would have asked.
func TestObserveChangesNoDecision(t *testing.T) {
	dir := freshTaintScope(t)
	without, observe := taintPolicy(), handlesPolicy()
	taintByShell(t, observe, "t-observe")
	call := fetchCall(dir, "t-observe", "1", "https://pypi.org/simple/unissued")
	before, after := without.Authorize(call), observe.Authorize(call)
	if before.Decision != after.Decision || before.Rule != after.Rule || before.Reason != after.Reason {
		t.Errorf("observe changed the decision: %+v, without handles %+v", after, before)
	}
	if after.WouldAsk != RuleFetchURLNotIssued || before.WouldAsk != "" {
		t.Errorf("would_ask is %q under observe and %q without handles", after.WouldAsk, before.WouldAsk)
	}
}

func TestAHandlesBlockOutOfBoundsRefusesNamingTheKey(t *testing.T) {
	raw := shippedPolicyText(t)
	const good = `"handles": {"mode": "ask", "urls_per_body_max": 64, "urls_per_begin_max": 16, "per_trace_max": 512}`
	if !strings.Contains(raw, good) {
		t.Fatalf("control: the shipped policy no longer carries %s", good)
	}
	for want, bad := range map[string]string{
		"handles.mode":  strings.Replace(good, `"ask"`, `"loud"`, 1),
		"per_trace_max": strings.Replace(good, `"per_trace_max": 512`, `"per_trace_max": 0`, 1),
	} {
		if _, err := loadFromText(t, strings.Replace(raw, good, bad, 1)); err == nil || !strings.Contains(err.Error(), want) {
			t.Errorf("a bad %s loaded or did not name it: %v", want, err)
		}
	}
}

func restartHandles() {
	handlesMu.Lock()
	defer handlesMu.Unlock()
	handles = map[string]map[string]int64{}
	pageLinks = map[string]map[string]bool{}
	handlesLedgerLoaded = false
}

func TestAnUnreadableHandlesLedgerIssuesNothing(t *testing.T) {
	dir := freshTaintScope(t)
	SetTaintLedgerDir(dir)
	t.Cleanup(func() { SetTaintLedgerDir("") })
	handlesPolicy().IssueOwnerURLs("t-torn", []string{"https://pypi.org/a"})
	if err := os.WriteFile(filepath.Join(dir, "handles-ledger"), []byte("{torn\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	if restartHandles(); Issued("t-torn", "https://pypi.org/a") {
		t.Error("a handle survived a ledger this gateway could not read")
	}
}

// A FRAGMENT FROM A FAILED APPEND IS NOT GLUED ONTO THE NEXT ROW. A write cut short by a full disk
// leaves part of a row; the rows written after it used to join it into one unreadable line, and one
// unreadable line anywhere makes the whole ledger load nothing, so every handle asked again after
// the next restart. Nothing whole is lost.
func TestARowAppendedAfterAFragmentLeavesTheHandlesReadable(t *testing.T) {
	dir := freshTaintScope(t)
	SetTaintLedgerDir(dir)
	t.Cleanup(func() { SetTaintLedgerDir("") })
	p := handlesPolicy()
	urls := map[string]string{"t-1": "https://pypi.org/a", "t-2": "https://pypi.org/b", "t-3": "https://pypi.org/c"}

	p.IssueOwnerURLs("t-1", []string{urls["t-1"]})
	f, err := os.OpenFile(filepath.Join(dir, "handles-ledger"), os.O_APPEND|os.O_WRONLY, 0)
	if err != nil {
		t.Fatalf("opening the ledger to stage the fragment: %v", err)
	}
	if _, err := f.WriteString(`{"trace":"t-torn","url":"https://pyp`); err != nil {
		t.Fatalf("staging the fragment: %v", err)
	}
	f.Close()
	p.IssueOwnerURLs("t-2", []string{urls["t-2"]})
	p.IssueOwnerURLs("t-3", []string{urls["t-3"]})

	restartHandles()
	for trace, url := range urls {
		if !Issued(trace, url) {
			t.Errorf("%s lost its handle across a restart after a failed write and good ones", trace)
		}
	}
}

// tearHandlesLedger appends what an interrupted write leaves at the end of the handles ledger: the
// start of a row and no newline.
func tearHandlesLedger(t *testing.T, dir, fragment string) {
	t.Helper()
	f, err := os.OpenFile(filepath.Join(dir, "handles-ledger"), os.O_APPEND|os.O_WRONLY, 0)
	if err != nil {
		t.Fatalf("opening the ledger to tear it: %v", err)
	}
	defer f.Close()
	if _, err := f.WriteString(fragment); err != nil {
		t.Fatalf("tearing the ledger: %v", err)
	}
}

// A TORN LAST LINE IS A POWER CUT, NOT AN UNREADABLE LEDGER. It is the one shape an interrupted
// append leaves, and the handle it would have issued was never remembered (a row is written before
// its handle is), so skipping it costs at most that one ask. Dropping every handle over it cost an
// ask for each URL the owner and a delivered page had issued. A bad line a newline follows is still
// not a crash's doing and still loads nothing (TestAnUnreadableHandlesLedgerIssuesNothing).
func TestATornLastLineOfTheHandlesLedgerIsSkippedAndRepaired(t *testing.T) {
	dir := freshTaintScope(t)
	SetTaintLedgerDir(dir)
	t.Cleanup(func() { SetTaintLedgerDir("") })
	p := handlesPolicy()
	p.IssueOwnerURLs("t-1", []string{"https://pypi.org/a"})
	tearHandlesLedger(t, dir, `{"trace":"t-torn","url":"https://pyp`)

	restartHandles()
	if !Issued("t-1", "https://pypi.org/a") {
		t.Error("one torn last line dropped every handle the ledger held")
	}
	body, err := os.ReadFile(filepath.Join(dir, "handles-ledger"))
	if err != nil {
		t.Fatalf("reading the ledger back: %v", err)
	}
	if strings.Contains(string(body), "t-torn") || !strings.HasSuffix(string(body), "\n") {
		t.Errorf("the torn row was not compacted away, so every start reports it again:\n%s", body)
	}
}

// A TORN LAST LINE THAT MAY BE A RELEASE DROPS THE HANDLES OF THE TRACE IT NAMES. An issue row and a
// release share their first fields and differ only in the `at` that comes last, so a fragment that
// names a trace cannot say which it was. Skipping it as an issue would let the release a power cut
// interrupted restore its handle; the trace it names loses its handles instead, which costs an ask in
// either reading. Other traces keep theirs. What stays true is only that the ledger returns to the
// state before a release nobody was told succeeded: a fragment cut before the trace's closing quote
// names nothing, and a batch torn part-way never wrote the releases after the torn one.
func TestATornReleaseDropsTheHandlesOfTheTraceItNames(t *testing.T) {
	dir := freshTaintScope(t)
	SetTaintLedgerDir(dir)
	t.Cleanup(func() { SetTaintLedgerDir("") })
	p := handlesPolicy()
	p.IssueOwnerURLs("t-released", []string{"https://pypi.org/a"})
	p.IssueOwnerURLs("t-kept", []string{"https://pypi.org/b"})
	tearHandlesLedger(t, dir, `{"trace":"t-released","url":"https://pypi.org/a"`)

	restartHandles()
	if Issued("t-released", "https://pypi.org/a") {
		t.Error("a release torn by a power cut resurrected the handle it released")
	}
	if !Issued("t-kept", "https://pypi.org/b") {
		t.Error("a torn last line dropped the handles of a trace it does not name")
	}
}

// A RELEASE THAT FAILED TO APPEND IS STILL A RELEASE AT THE NEXT RESTART. `ReleaseHandles` answers success
// and forgets the handles in memory whatever the append did, so a failed append leaves the file behind what
// this process has acknowledged: the ledger is rewritten from memory at once, and a restart before any later
// write does not bring the handle back.
func TestAReleaseThatFailedToAppendIsStillReleasedAtOnceAtARestart(t *testing.T) {
	if os.Geteuid() == 0 {
		t.Skip("root bypasses file permissions; this case needs a ledger the owner itself cannot write")
	}
	dir := freshTaintScope(t)
	SetTaintLedgerDir(dir)
	t.Cleanup(func() { SetTaintLedgerDir("") })
	p := handlesPolicy()
	p.IssueOwnerURLs("t-released", []string{"https://pypi.org/a"})

	if err := os.Chmod(filepath.Join(dir, "handles-ledger"), 0o400); err != nil {
		t.Fatalf("wedging the ledger: %v", err)
	}
	ReleaseHandles([]string{"t-released"}) // the append fails; the rewrite from memory does not

	restartHandles() // no write came between the release and the restart
	if Issued("t-released", "https://pypi.org/a") {
		t.Error("a release this process acknowledged came back at the restart, because the file was left as it was")
	}
}

// WHEN THE REWRITE FAILS TOO the file stays behind the process, and the next write catches it up before it
// appends (a handle released here does not come back at a restart that follows that write).
func TestAReleaseNothingCouldWriteIsStillReleasedAfterTheNextWrite(t *testing.T) {
	if os.Geteuid() == 0 {
		t.Skip("root bypasses file permissions; this case needs a ledger the owner itself cannot write")
	}
	dir := freshTaintScope(t)
	SetTaintLedgerDir(dir)
	t.Cleanup(func() { SetTaintLedgerDir("") })
	p := handlesPolicy()
	p.IssueOwnerURLs("t-released", []string{"https://pypi.org/a"})

	path := filepath.Join(dir, "handles-ledger")
	if err := os.Chmod(path, 0o400); err != nil {
		t.Fatalf("wedging the ledger: %v", err)
	}
	if err := os.Chmod(dir, 0o500); err != nil { // the replacement file cannot be made either
		t.Fatalf("wedging the folder: %v", err)
	}
	ReleaseHandles([]string{"t-released"})
	for _, unwedge := range []struct {
		path string
		mode os.FileMode
	}{{dir, 0o700}, {path, 0o600}} {
		if err := os.Chmod(unwedge.path, unwedge.mode); err != nil {
			t.Fatalf("unwedging %s: %v", unwedge.path, err)
		}
	}
	p.IssueOwnerURLs("t-kept", []string{"https://pypi.org/b"}) // the next write

	restartHandles()
	if Issued("t-released", "https://pypi.org/a") {
		t.Error("a release this process acknowledged came back at the restart, because the next write " +
			"appended to a file that never learned of it")
	}
	if !Issued("t-kept", "https://pypi.org/b") {
		t.Error("the write after the failure did not reach the ledger")
	}
}

// A COMPACTION IS ON DISK BEFORE IT REPLACES THE LEDGER, and the swap itself outlives a power cut.
func TestTheHandlesCompactionIsSyncedBeforeAndAfterTheRename(t *testing.T) {
	dir := freshTaintScope(t)
	SetTaintLedgerDir(dir)
	t.Cleanup(func() { SetTaintLedgerDir("") })
	handlesPolicy().IssueOwnerURLs("t-1", []string{"https://pypi.org/a"})

	var steps []string
	ledgerfile.Observe = func(event, path string) { steps = append(steps, event+" "+filepath.Base(path)) }
	t.Cleanup(func() { ledgerfile.Observe = nil })
	restartHandles()
	Issued("t-1", "https://pypi.org/a") // the load compacts

	want := "sync handles-ledger.compact, rename handles-ledger.compact, syncdir " + filepath.Base(dir)
	if got := strings.Join(steps, ", "); got != want {
		t.Errorf("the compaction did %q, want %q", got, want)
	}
}

// A REDIRECT FROM AN ISSUED URL IS FOLLOWED. A search issued https://www.python.org/downloads/latest/, which answers with a
// redirect to the release's own page; the hop was refused as "no address from your message", with no card. The hop is the server's: the
// model chose none of it, so the issued-URL rule does not ask about it, and every other rule still does. A hop issues nothing: the model's
// own fetch of the same address in the same tainted turn is still a card.
func TestARedirectFromAnIssuedURLIsFollowedAndIssuesNothing(t *testing.T) {
	dir := freshTaintScope(t)
	p := handlesAskPolicy()
	taintByShell(t, p, "t-hop")
	p.IssueDelivered("t-hop", nil, "Python Release Python 3.15.2 · https://www.python.org/downloads/latest/ · Python 3.15.2")
	if d := p.Authorize(fetchCall(dir, "t-hop", "s-0", "https://www.python.org/downloads/latest/")); d.Decision != DecisionAllow {
		t.Fatalf("control: the issued URL is %s/%s: %s", d.Decision, d.Rule, d.Reason)
	}
	hop := "https://www.python.org/downloads/release/python-3152/"
	if d := p.AuthorizeRedirect(fetchCall(dir, "t-hop", "s-1", hop)); d.Decision != DecisionAllow {
		t.Errorf("the redirect's hop to a public host is %s/%s, want it followed: %s", d.Decision, d.Rule, d.Reason)
	}
	if d := p.Authorize(fetchCall(dir, "t-hop", "s-2", hop)); d.Decision != DecisionNeedApproval || d.Rule != RuleFetchURLNotIssued {
		t.Errorf("the model's own fetch of the hop's address is %s/%s, want the issued-URL card: a hop issues nothing", d.Decision, d.Rule)
	}
	for _, to := range []string{"http://169.254.169.254/latest/meta-data/", "http://10.0.0.5/admin", "http://nas01.home.arpa/",
		"https://user:pw@example.com/"} {
		if d := p.AuthorizeRedirect(fetchCall(dir, "t-hop", "s-3", to)); d.Decision == DecisionAllow {
			t.Errorf("a redirect's hop to %s was allowed", to)
		}
	}
	asking := handlesAskPolicy()
	asking.Ask = map[string]string{AskRead: PostureAsk}
	if d := asking.AuthorizeRedirect(fetchCall(dir, "t-hop", "s-4", hop)); d.Decision != DecisionNeedApproval || d.Rule != RuleEgressAsks {
		t.Errorf("under read: ask the hop to an unlisted host is %s/%s, want the owner's own ask", d.Decision, d.Rule)
	}
}

// A link a search delivered, opened unchanged, asked as private data because its slug read as an ID after a
// licence word. An issued URL holds no word the model chose (Issued): it came from outside, after the search that brought it passed this
// check. A URL nobody issued is still read.
func TestALinkASearchDeliveredIsNotReadAsTheOwnersPrivateData(t *testing.T) {
	dir := freshScope(t)
	ForgetTaint()
	t.Cleanup(ForgetTaint)
	p := shippedPolicy(t)
	p.PrivateCheck = marksInForce(t, nil).PrivateCheck
	const link = "https://guides.example/how-to-renew-your-drivers-license-by-mail-2031-step-by-step-guide"
	wantRule(t, "the link before any search delivered it", p.Authorize(fetchCall(dir, "t-other", "s-0", link)), DecisionNeedApproval, RulePrivateData)
	p.IssueDelivered("t-search", nil, "How to renew by mail · "+link+" · a step-by-step guide")
	wantRule(t, "the link the search delivered", p.Authorize(fetchCall(dir, "t-search", "s-1", link)), DecisionAllow, RuleAllowed)
	wantRule(t, "the link with a word added", p.Authorize(fetchCall(dir, "t-search", "s-2", link+"-x1")), DecisionNeedApproval, RulePrivateData)
}

// An issued URL skips the ID-shape match only: a mark of the owner's notes it carries still asks, and under "Private data leaving: deny" is refused.
// A search result that echoes the owner's value back is issued, and opening it would carry the value to a second host.
func TestAnIssuedLinkCarryingAMarkStillAsks(t *testing.T) {
	dir := freshScope(t)
	ForgetTaint()
	t.Cleanup(ForgetTaint)
	p := shippedPolicy(t)
	marked := marksInForce(t, notes, samLee...)
	p.PrivateCheck = marked.PrivateCheck
	const link = "https://people.example/profile/sam-lee"
	p.IssueDelivered("t-echo", nil, "A profile · "+link+" · and more")
	wantRule(t, "an issued link carrying a mark", p.Authorize(fetchCall(dir, "t-echo", "s-1", link)), DecisionNeedApproval, RulePrivateData)
	p.Ask = map[string]string{AskPrivate: PostureDeny}
	wantRule(t, "an issued link carrying a mark under deny", p.Authorize(fetchCall(dir, "t-echo", "s-2", link)), DecisionDeny, RulePrivateData)
}
