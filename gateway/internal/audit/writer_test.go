package audit

import (
	"encoding/json"
	"errors"
	"go/ast"
	"go/parser"
	"go/token"
	"os"
	"path/filepath"
	"runtime"
	"strings"
	"sync"
	"testing"
	"time"

	"openassist/gateway/internal/policy"
)

// A ROW IS ON DISK BEFORE THE DECISION IS ANSWERED.
//
// The writer is asynchronous so that a slow disk does not serialise authorisation. That is
// only safe while `Record` still waits for its own row: an async writer whose callers do not
// wait is a log that loses whatever was in flight when the process died, which is exactly the
// window an attacker would pick.
func TestRecordDoesNotReturnUntilTheRowIsDurable(t *testing.T) {
	dir := t.TempDir()
	auditor, err := NewAuditor(dir, testLimits)
	if err != nil {
		t.Fatalf("NewAuditor: %v", err)
	}
	defer auditor.Close()

	call := policy.ToolCall{TraceID: "t-1", SpanID: "s-1", Ns: "work", Tool: "Read"}
	decision := policy.Decision{Decision: policy.DecisionAllow, Rule: policy.RuleAllowed}
	if err := auditor.Record(call, decision, 1); err != nil {
		t.Fatalf("Record: %v", err)
	}

	// Read the file WITHOUT closing the auditor: if Record returned before the write, this
	// finds an empty file.
	if lines := countLines(t, dir); lines != 1 {
		t.Errorf("after Record returned the log holds %d lines, want 1 — the caller was "+
			"told the decision was recorded before it was", lines)
	}
}

// EVERY ROW SURVIVES A BURST. A bounded queue is correct; a bounded queue that drops when
// full is a log with holes in it at exactly the moment there was the most to see.
func TestNoRowIsLostUnderConcurrentLoad(t *testing.T) {
	dir := t.TempDir()
	auditor, err := NewAuditor(dir, testLimits)
	if err != nil {
		t.Fatalf("NewAuditor: %v", err)
	}

	// SIXTEEN CALLERS ON ONE KEY, a queue four deep, one writer that syncs every row. What this pins is that a
	// full queue blocks its senders and never drops a row; it does not pin how fast the disk is. The shipped
	// deadline (five seconds, one timer over the wait for a slot and for the writer to TAKE the row; a row the
	// writer has taken is waited out with no deadline) is spent by any single sync that stalls that long while
	// others queue behind it, and a loaded machine has one now and then: a few of 640 rows were refused on a loaded runner.
	// The deadline's own refusal is pinned where it is shortened (the tests below and fairness_test.go),
	// and TestTheShippedRecordDeadlineIsAWindowNotAHairTrigger pins the shipped value, so this instance's is
	// lifted to a ceiling no loaded machine reaches.
	settleRecordDeadline(auditor)

	const writers, each = 16, 40
	var wg sync.WaitGroup
	var failures int64
	var mu sync.Mutex
	for w := 0; w < writers; w++ {
		wg.Add(1)
		go func(w int) {
			defer wg.Done()
			for i := 0; i < each; i++ {
				call := policy.ToolCall{TraceID: "t", SpanID: "s", Ns: "work", Tool: "Read"}
				d := policy.Decision{Decision: policy.DecisionAllow, Rule: policy.RuleAllowed}
				if err := auditor.Record(call, d, 1); err != nil {
					mu.Lock()
					failures++
					mu.Unlock()
				}
			}
		}(w)
	}
	wg.Wait()
	if err := auditor.Close(); err != nil {
		t.Fatalf("Close: %v", err)
	}

	if failures != 0 {
		t.Errorf("%d rows were refused under ordinary concurrency; a full queue must block its "+
			"senders until the writer catches up, not refuse them", failures)
	}
	if got := countLines(t, dir); got != writers*each {
		t.Errorf("the log holds %d lines, want %d — %d decisions left no trace",
			got, writers*each, writers*each-got)
	}
}

// THE SHIPPED DEADLINE, PINNED BY ITS BOUNDS. The tests that lift or shorten a deadline never touch the one
// production runs with, and the burst test above no longer fails when it is too tight. A fresh auditor carries
// `defaultRecordDeadline`, which stays long enough that an ordinary disk hiccup is invisible and short enough
// that a wedged disk produces refusals somebody notices (writer.go's own words for it).
func TestTheShippedRecordDeadlineIsAWindowNotAHairTrigger(t *testing.T) {
	auditor, err := NewAuditor(t.TempDir(), testLimits)
	if err != nil {
		t.Fatalf("NewAuditor: %v", err)
	}
	defer auditor.Close()
	if auditor.recordDeadline != defaultRecordDeadline {
		t.Errorf("a new auditor waits %v for the writer, not the shipped %v", auditor.recordDeadline, defaultRecordDeadline)
	}
	if defaultRecordDeadline < 2*time.Second || defaultRecordDeadline > 30*time.Second {
		t.Errorf("the shipped record deadline is %v; it must stay between 2s (a disk hiccup is invisible) and 30s "+
			"(a wedged disk is noticed)", defaultRecordDeadline)
	}
}

// AND THE CHAIN SURVIVES IT TOO. One writer goroutine is what makes `prev` serial; two
// would chain concurrent rows to the same parent and break the chain they extend.
func TestTheHashChainIsUnbrokenAfterAConcurrentBurst(t *testing.T) {
	dir := t.TempDir()
	auditor, err := NewAuditor(dir, testLimits)
	if err != nil {
		t.Fatalf("NewAuditor: %v", err)
	}
	var wg sync.WaitGroup
	for w := 0; w < 8; w++ {
		wg.Add(1)
		go func() {
			defer wg.Done()
			for i := 0; i < 20; i++ {
				_ = auditor.Record(
					policy.ToolCall{Ns: "work", Tool: "Read"},
					policy.Decision{Decision: policy.DecisionAllow, Rule: policy.RuleAllowed}, 1)
			}
		}()
	}
	wg.Wait()
	auditor.Close()

	lines := readLines(t, dir)
	if len(lines) < 100 {
		t.Fatalf("only %d lines to verify", len(lines))
	}
	want := ChainGenesis
	for i, line := range lines {
		if got := prevOf(t, line); got != want {
			t.Fatalf("line %d chains to %q, want %q — two rows chained to one parent", i, got, want)
		}
		want = lineHash([]byte(line))
	}
}

// THE SHAPE THAT MUST NEVER APPEAR: a send to the queue with a `default:` branch.
//
// A source-level assertion, deliberately. The behaviour it forbids is a row being dropped
// under load, and the only way to observe that in a test is to build the load that triggers
// it — which is a race somebody's laptop will pass and CI will not. What CAN be pinned
// exactly is the construct, because a non-blocking send is the single way this file could
// acquire the behaviour: `select` over `a.queue` with a default arm.
func TestTheWriterHasNoDropBranch(t *testing.T) {
	fset := token.NewFileSet()
	file, err := parser.ParseFile(fset, "writer.go", nil, 0)
	if err != nil {
		t.Fatalf("parsing writer.go: %v", err)
	}
	found := 0
	ast.Inspect(file, func(n ast.Node) bool {
		sel, ok := n.(*ast.SelectStmt)
		if !ok {
			return true
		}
		var sendsToQueue, hasDefault bool
		for _, clause := range sel.Body.List {
			comm, ok := clause.(*ast.CommClause)
			if !ok {
				continue
			}
			if comm.Comm == nil {
				hasDefault = true
				continue
			}
			if send, isSend := comm.Comm.(*ast.SendStmt); isSend && namesTheQueue(send.Chan) {
				sendsToQueue = true
			}
		}
		if sendsToQueue {
			found++
		}
		if sendsToQueue && hasDefault {
			t.Errorf("%s: a send to the audit queue has a default branch. That makes the "+
				"send non-blocking, which means a full queue DROPS the row — and a dropped "+
				"row is indistinguishable from a call that never happened, which is the one "+
				"thing this log exists to tell apart. Block, or refuse.",
				fset.Position(sel.Pos()))
		}
		return true
	})
	// THE GUARD MUST HAVE A SUBJECT. This walk looked for `a.queue <- item` by its
	// selector, so renaming the channel to a local made it find nothing and pass forever —
	// a sweep that cannot go vacuous is the only kind worth having.
	if found == 0 {
		t.Fatal("no send to the audit queue was found in writer.go, so this test checked " +
			"nothing. Either the send moved, or it was spelled a way `namesTheQueue` does " +
			"not recognise; fix that rather than the count.")
	}
}

// namesTheQueue reports whether a channel expression is the audit queue, under either
// spelling: the field itself, or a local bound to it before the send.
func namesTheQueue(expr ast.Expr) bool {
	switch e := expr.(type) {
	case *ast.Ident:
		return e.Name == "queue"
	case *ast.SelectorExpr:
		return e.Sel.Name == "queue"
	}
	return false
}

// A BACKLOG IS A REFUSAL, NOT A WARNING. Proven against a writer that is genuinely stuck:
// the file is closed underneath it, so every write fails and the queue fills.
func TestAWedgedWriterRefusesRatherThanReturningSuccess(t *testing.T) {
	dir := t.TempDir()
	auditor, err := NewAuditor(dir, testLimits)
	if err != nil {
		t.Fatalf("NewAuditor: %v", err)
	}

	// Close the underlying file out from under the writer. Every write now errors, which is
	// the failure a full disk produces without needing one.
	auditor.mu.Lock()
	_ = auditor.file.Close()
	auditor.mu.Unlock()

	err = auditor.Record(
		policy.ToolCall{Ns: "work", Tool: "Read"},
		policy.Decision{Decision: policy.DecisionAllow, Rule: policy.RuleAllowed}, 1)
	if err == nil {
		t.Error("a decision whose row could not be written was reported as recorded; the " +
			"caller then allows an action on the promise of an audit trail that does not exist")
	}
}

// walkLikeTheVerifier is what core/security/audit.py does with a day's file: a line that is not
// JSON is chained by its raw bytes, a line that is must name the hash of the line before it. It
// returns how many lines were not JSON, and fails on the first row whose parent is wrong.
func walkLikeTheVerifier(t *testing.T, dir string) (unparseable, rows int) {
	t.Helper()
	prev := ChainGenesis
	for i, line := range readLines(t, dir) {
		var row map[string]any
		if err := json.Unmarshal([]byte(line), &row); err != nil {
			unparseable++
			prev = lineHash([]byte(line))
			continue
		}
		rows++
		if got, _ := row["prev"].(string); got != prev {
			t.Fatalf("line %d names %q as its parent, want %q: the chain is broken here\n%s",
				i+1, got, prev, strings.Join(readLines(t, dir), "\n"))
		}
		prev = lineHash([]byte(line))
	}
	return unparseable, rows
}

// appendFragment is what a write cut short by a full disk, or by a power cut, leaves at the end
// of a log: the start of a row and no newline.
func appendFragment(t *testing.T, dir string) {
	t.Helper()
	appendRaw(t, dir, `{"ts_ms":1,"trace_id":"t-torn","span_id":"s-to`)
}

// appendRaw appends bytes with no newline to the day's one audit file.
func appendRaw(t *testing.T, dir, fragment string) {
	t.Helper()
	matches, _ := filepath.Glob(filepath.Join(dir, "gateway-*.jsonl"))
	if len(matches) != 1 {
		t.Fatalf("want one audit file to tear, got %v", matches)
	}
	f, err := os.OpenFile(matches[0], os.O_APPEND|os.O_WRONLY, 0)
	if err != nil {
		t.Fatalf("opening %s to stage the fragment: %v", matches[0], err)
	}
	defer f.Close()
	if _, err := f.WriteString(fragment); err != nil {
		t.Fatalf("staging the fragment: %v", err)
	}
}

// A FRAGMENT AT THE END OF THE LOG IS NOT GLUED ONTO THE NEXT ROW.
//
// A failed or interrupted write leaves part of a line. Appending the next row straight after it
// made one unreadable line of the two, and the hash the verifier computes for that line is not
// the one the writer used for the row, so every row after it read as a permanent break. The
// fragment keeps its own line (the verifier chains an unreadable line by its raw bytes and the
// ingest counts lines, so nothing already written is rewritten or removed), the next row starts
// on a new line, and it names the fragment as its parent.
func TestARowAfterAFragmentStartsItsOwnLineAndStaysChained(t *testing.T) {
	record := func(t *testing.T, a *Auditor, span string) {
		t.Helper()
		if err := a.Record(readCall(span), allowDecision, 1); err != nil {
			t.Fatalf("recording %s: %v", span, err)
		}
	}
	t.Run("a write that failed in this process", func(t *testing.T) {
		dir := t.TempDir()
		a, err := NewAuditor(dir, testLimits)
		if err != nil {
			t.Fatalf("NewAuditor: %v", err)
		}
		record(t, a, "s1")
		appendFragment(t, dir)
		record(t, a, "s2")
		record(t, a, "s3")
		a.Close()
		if bad, rows := walkLikeTheVerifier(t, dir); bad != 1 || rows != 3 {
			t.Errorf("%d unreadable lines and %d rows, want the fragment alone on its line and 3 rows", bad, rows)
		}
	})
	t.Run("a crash before the restart", func(t *testing.T) {
		dir := t.TempDir()
		a, err := NewAuditor(dir, testLimits)
		if err != nil {
			t.Fatalf("NewAuditor: %v", err)
		}
		record(t, a, "s1")
		a.Close()
		appendFragment(t, dir)

		b, err := NewAuditor(dir, testLimits)
		if err != nil {
			t.Fatalf("NewAuditor after the crash: %v", err)
		}
		record(t, b, "s2")
		record(t, b, "s3")
		b.Close()
		if bad, rows := walkLikeTheVerifier(t, dir); bad != 1 || rows != 3 {
			t.Errorf("%d unreadable lines and %d rows, want the fragment alone on its line and 3 rows", bad, rows)
		}
	})
	t.Run("across a day rollover", func(t *testing.T) {
		dir := t.TempDir()
		a, err := NewAuditor(dir, testLimits)
		if err != nil {
			t.Fatalf("NewAuditor: %v", err)
		}
		record(t, a, "s1")
		// Today's file becomes an earlier day's (the open handle follows the rename), and the
		// failed write is staged at its end. The next row belongs to a later day, so it opens a
		// new file, and still has to name the fragment that ended the old one.
		today := filepath.Join(dir, "gateway-"+a.current+".jsonl")
		if err := os.Rename(today, filepath.Join(dir, "gateway-19990101.jsonl")); err != nil {
			t.Fatalf("ageing the file: %v", err)
		}
		appendFragment(t, dir)
		a.current = "19990101"
		record(t, a, "s2")
		a.Close()
		matches, _ := filepath.Glob(filepath.Join(dir, "gateway-*.jsonl"))
		if len(matches) != 2 {
			t.Fatalf("want two daily files, got %v", matches)
		}
		if bad, rows := walkLikeTheVerifier(t, dir); bad != 1 || rows != 2 {
			t.Errorf("%d unreadable lines and %d rows, want the fragment alone on its line and 2 rows", bad, rows)
		}
	})
}

// A FRAGMENT TORN INSIDE A CHARACTER IS HASHED AS THE VERIFIER READS IT. The Python verifier and
// ingest read the file as UTF-8 with errors="replace" and hash what they decoded, so a fragment cut
// inside an em dash (E2 80 of E2 80 94) is hashed with one U+FFFD where the raw bytes were. The
// row after it names that hash; naming the raw bytes' hash read as a permanent break. The hex is
// what Python computes (`tests/security/test_audit_chain.py` pins the same string): change neither
// side alone.
func TestAFragmentTornInsideACharacterIsHashedAsThePythonVerifierReadsIt(t *testing.T) {
	const fragment = "{\"reason\":\"a \xe2\x80"
	const pythonHash = "2db3bfd695fd7ff4ff9dbc32cd6ef2be8339aa56298def05b502e999c1936297"
	lastPrev := func(t *testing.T, dir string) string {
		t.Helper()
		lines := readLines(t, dir)
		return prevOf(t, lines[len(lines)-1])
	}
	t.Run("a write that failed in this process", func(t *testing.T) {
		dir := t.TempDir()
		a, err := NewAuditor(dir, testLimits)
		if err != nil {
			t.Fatalf("NewAuditor: %v", err)
		}
		if err := a.Record(readCall("s1"), allowDecision, 1); err != nil {
			t.Fatalf("recording s1: %v", err)
		}
		appendRaw(t, dir, fragment)
		if err := a.Record(readCall("s2"), allowDecision, 1); err != nil {
			t.Fatalf("recording s2: %v", err)
		}
		a.Close()
		if got := lastPrev(t, dir); got != pythonHash {
			t.Errorf("the row after the fragment names %s, want the hash Python computes, %s", got, pythonHash)
		}
	})
	t.Run("a crash before the restart", func(t *testing.T) {
		dir := t.TempDir()
		a, err := NewAuditor(dir, testLimits)
		if err != nil {
			t.Fatalf("NewAuditor: %v", err)
		}
		if err := a.Record(readCall("s1"), allowDecision, 1); err != nil {
			t.Fatalf("recording s1: %v", err)
		}
		a.Close()
		appendRaw(t, dir, fragment)
		b, err := NewAuditor(dir, testLimits)
		if err != nil {
			t.Fatalf("NewAuditor after the crash: %v", err)
		}
		if err := b.Record(readCall("s2"), allowDecision, 1); err != nil {
			t.Fatalf("recording s2: %v", err)
		}
		b.Close()
		if got := lastPrev(t, dir); got != pythonHash {
			t.Errorf("the row after the restart names %s, want the hash Python computes, %s", got, pythonHash)
		}
	})
}

func countLines(t *testing.T, dir string) int {
	t.Helper()
	return len(readLines(t, dir))
}

func readLines(t *testing.T, dir string) []string {
	t.Helper()
	entries, err := os.ReadDir(dir)
	if err != nil {
		t.Fatalf("reading %s: %v", dir, err)
	}
	var out []string
	for _, entry := range entries {
		if !strings.HasPrefix(entry.Name(), "gateway-") {
			continue
		}
		body, err := os.ReadFile(filepath.Join(dir, entry.Name()))
		if err != nil {
			continue
		}
		for _, line := range strings.Split(string(body), "\n") {
			if strings.TrimSpace(line) != "" {
				out = append(out, line)
			}
		}
	}
	return out
}

func prevOf(t *testing.T, line string) string {
	t.Helper()
	const key = `"prev":"`
	i := strings.Index(line, key)
	if i < 0 {
		t.Fatalf("no prev field in %s", line)
	}
	rest := line[i+len(key):]
	return rest[:strings.IndexByte(rest, '"')]
}

// SHUTDOWN IS A MOMENT OTHER GOROUTINES ARE STILL IN. The gateway closes its auditor while
// requests are in flight, and the old Close raced every one of them: it closed the queue
// and nil'd the field while a concurrent decision was selecting on it.
//
// Three outcomes are acceptable for a decision that lands in that window and exactly three:
// the row is written, or the caller is REFUSED, or the caller is refused for a backlog.
// What is not acceptable is a panic, a silent success, or a row nobody wrote. Run this under
// -race; without the gate in `enqueue` it reports a write/read on the queue field, and
// without the ordering in `Close` it panics on a send to a closed channel.
func TestClosingWhileDecisionsAreInFlightNeitherPanicsNorLosesARow(t *testing.T) {
	for attempt := 0; attempt < 20; attempt++ {
		dir := t.TempDir()
		auditor, err := NewAuditor(dir, testLimits)
		if err != nil {
			t.Fatal(err)
		}

		const callers = 16
		var wg sync.WaitGroup
		refused := make([]error, callers)
		start := make(chan struct{})
		for i := 0; i < callers; i++ {
			wg.Add(1)
			go func(i int) {
				defer wg.Done()
				<-start
				refused[i] = auditor.Record(
					policy.ToolCall{TraceID: "t", SpanID: "s", Ns: "work", Tool: "Read"},
					policy.Decision{Decision: policy.DecisionAllow, Rule: "allowed"}, 1)
			}(i)
		}

		closeErr := make(chan error, 1)
		go func() { <-start; closeErr <- auditor.Close() }()

		close(start)
		wg.Wait()
		if err := <-closeErr; err != nil {
			t.Fatalf("attempt %d: closing: %v", attempt, err)
		}

		// Every caller either got its row written or was told it was not. A nil error is a
		// promise that the line is on disk, so count the promises and count the lines.
		promised := 0
		for _, err := range refused {
			if err == nil {
				promised++
				continue
			}
			if !errors.Is(err, ErrAuditClosed) && !errors.Is(err, ErrAuditBacklog) {
				t.Fatalf("attempt %d: unexpected refusal %v", attempt, err)
			}
		}
		if got := countAuditLines(t, dir); got != promised {
			t.Fatalf("attempt %d: %d callers were told their row was written and %d lines "+
				"are on disk", attempt, promised, got)
		}
	}
}

func countAuditLines(t *testing.T, dir string) int {
	t.Helper()
	names, err := filepath.Glob(filepath.Join(dir, "gateway-*.jsonl"))
	if err != nil {
		t.Fatal(err)
	}
	total := 0
	for _, name := range names {
		body, err := os.ReadFile(name)
		if err != nil {
			t.Fatal(err)
		}
		total += len(strings.Split(strings.TrimRight(string(body), "\n"), "\n"))
		if len(strings.TrimSpace(string(body))) == 0 {
			total = 0
		}
	}
	return total
}

// holdingAuditor is an Auditor whose writer blocks inside its first write until release, so a
// test decides exactly where in a row's life its caller's deadline lands. The sink still ends
// in the REAL writeNow, so whatever the writer does take reaches the file.
func holdingAuditor(t *testing.T) (a *Auditor, dir string, entered <-chan struct{}, release func()) {
	t.Helper()
	dir = t.TempDir()
	a, err := newAuditor(dir, testLimits)
	if err != nil {
		t.Fatalf("newAuditor: %v", err)
	}
	gate := make(chan struct{})
	in := make(chan struct{}, 1)
	a.writeNowFn = func(rec auditRecord) error {
		select {
		case in <- struct{}{}:
		default:
		}
		<-gate
		return a.writeNow(rec)
	}
	a.start()
	var once sync.Once
	release = func() { once.Do(func() { close(gate) }) }
	t.Cleanup(func() { release(); _ = a.Close() })
	return a, dir, in, release
}

// A REFUSED ROW IS NEVER WRITTEN. A Record whose deadline expires after its row was queued
// answers ErrAuditBacklog, so the row must not appear after Close drains the queue: a line
// for a decision the caller was told was refused is a record of an action that never ran.
func TestARowWithdrawnAfterQueueingLeavesNoLineAfterClose(t *testing.T) {
	a, dir, entered, release := holdingAuditor(t)
	decision := policy.Decision{Decision: policy.DecisionAllow, Rule: policy.RuleAllowed}

	// The writer is held inside a first row, so the second one queues behind it and waits.
	first := make(chan error, 1)
	go func() {
		first <- a.RecordAs("first", policy.ToolCall{SpanID: "kept-row", Ns: "work", Tool: "Read"}, decision, 1)
	}()
	<-entered
	a.recordDeadline = 100 * time.Millisecond

	err := a.RecordAs("second", policy.ToolCall{SpanID: "withdrawn-row", Ns: "work", Tool: "Read"}, decision, 1)
	if err != ErrAuditBacklog {
		t.Fatalf("a row queued behind a held writer: got %v, want ErrAuditBacklog", err)
	}
	release()
	if err := <-first; err != nil {
		t.Fatalf("the row the writer had taken: %v", err)
	}
	if err := a.Close(); err != nil {
		t.Fatalf("Close: %v", err)
	}
	lines := readLines(t, dir)
	if len(lines) != 1 || !strings.Contains(lines[0], "kept-row") {
		t.Fatalf("after Close the log holds %d lines %v, want only the row the writer took", len(lines), lines)
	}
}

// A ROW THE WRITER TOOK FIRST IS NEVER REFUSED. The deadline expires while the writer is
// inside this very row's write; the caller must wait that write out and report its result,
// because the line is going to exist.
func TestARowTheWriterTookBeforeTheDeadlineIsAnsweredNotRefused(t *testing.T) {
	a, dir, entered, release := holdingAuditor(t)
	a.recordDeadline = 100 * time.Millisecond
	decision := policy.Decision{Decision: policy.DecisionAllow, Rule: policy.RuleAllowed}

	done := make(chan error, 1)
	go func() {
		done <- a.RecordAs("taken", policy.ToolCall{SpanID: "taken-row", Ns: "work", Tool: "Read"}, decision, 1)
	}()
	<-entered
	// THE HANDSHAKE IS THE CALLER'S OWN STATE: after its deadline fires, a Record that lost the
	// swap blocks on `<-item.done` (a plain channel receive), whereas before it is parked in a
	// select. Wait until the Record is in that receive, so the deadline has demonstrably passed
	// with the writer still inside this row; only then let the write finish.
	waitForEnqueueReceive(t, done)
	release()
	if err := <-done; err != nil {
		t.Fatalf("a row the writer had already taken: got %v, want its write result (nil)", err)
	}
	if err := a.Close(); err != nil {
		t.Fatalf("Close: %v", err)
	}
	if lines := readLines(t, dir); len(lines) != 1 || !strings.Contains(lines[0], "taken-row") {
		t.Fatalf("the log holds %d lines %v, want the one row that was answered", len(lines), lines)
	}
}

// waitForEnqueueReceive polls, bounded, until a goroutine inside Auditor.enqueue is parked in a
// plain channel receive rather than a select: enqueue's wait on item.done once its deadline has
// fired and the writer had already taken the row. It fails at once if the Record answers first.
func waitForEnqueueReceive(t *testing.T, done chan error) {
	t.Helper()
	deadline := time.Now().Add(30 * time.Second)
	buf := make([]byte, 1<<20)
	for time.Now().Before(deadline) {
		if len(done) > 0 {
			t.Fatalf("the Record answered %v while the writer was still inside its row", <-done)
		}
		for _, g := range strings.Split(string(buf[:runtime.Stack(buf, true)]), "\n\n") {
			if strings.Contains(g, "(*Auditor).enqueue") && strings.Contains(g, "[chan receive") {
				return
			}
		}
		time.Sleep(time.Millisecond)
	}
	t.Fatal("the Record never reached the wait on its taken row after its deadline")
}

// A FACT ROW IS WRITTEN LATE, NEVER WITHDRAWN. RecordFactFor and the outcome rows record
// something that already happened and their caller carries on whatever they return, so a
// deadline that expires while the row is queued must leave the row in the queue to be
// written, not drop it from the chain for good.
func TestAFactRowQueuedPastItsDeadlineIsStillWritten(t *testing.T) {
	decision := policy.Decision{Decision: policy.DecisionAllow, Rule: policy.RuleAllowed}
	cases := map[string]func(a *Auditor, span string) error{
		"decision fact": func(a *Auditor, span string) error {
			return a.RecordFactFor(Attribution{CallerKey: "second"}, policy.ToolCall{SpanID: span, Ns: "work", Tool: "Read"}, decision, 1)
		},
		"outcome": func(a *Auditor, span string) error {
			return a.RecordOutcomeFor(Attribution{CallerKey: "second"}, policy.ToolCall{SpanID: span, Ns: "work", Tool: "Read"}, Outcome{}, 1)
		},
	}
	for name, record := range cases {
		t.Run(name, func(t *testing.T) {
			a, dir, entered, release := holdingAuditor(t)
			first := make(chan error, 1)
			go func() {
				first <- a.RecordAs("first", policy.ToolCall{SpanID: "kept-row", Ns: "work", Tool: "Read"}, decision, 1)
			}()
			<-entered
			a.recordDeadline = 100 * time.Millisecond

			if err := record(a, "fact-row"); err != ErrAuditBacklog {
				t.Fatalf("a fact row queued behind a held writer: got %v, want ErrAuditBacklog", err)
			}
			release()
			if err := <-first; err != nil {
				t.Fatalf("the row the writer had taken: %v", err)
			}
			if err := a.Close(); err != nil {
				t.Fatalf("Close: %v", err)
			}
			joined := strings.Join(readLines(t, dir), "\n")
			if !strings.Contains(joined, "kept-row") || !strings.Contains(joined, "fact-row") {
				t.Fatalf("after Close the log must hold the fact row written late; got:\n%s", joined)
			}
		})
	}
}
