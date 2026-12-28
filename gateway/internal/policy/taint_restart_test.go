package policy

import (
	"fmt"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"openassist/gateway/internal/attacks"
	"openassist/gateway/internal/ledgerfile"
)

// restartTaint simulates the one thing a real process restart does to this package's state:
// it empties the in-memory map and clears the "already loaded" flag, while leaving the ledger
// directory — and whatever `SetTaintLedgerDir` already points at — untouched. Mirrors how
// `approvals_restart_test.go` simulates the same thing for the spent-approval ledger.
func restartTaint(t *testing.T) {
	t.Helper()
	taintMu.Lock()
	taint = map[string][]taintEntry{}
	taintOrder = nil
	sessionPosture = map[string]sessionFlags{}
	traceSession = map[string]traceBinding{}
	pluginAnswers = map[string]*answerLog{}
	readStores = map[string]*readStore{}
	runReads = map[string]*runReadLog{}
	recallWords, spawnBriefs = map[string]*recallLog{}, map[string]spawnBrief{}
	cleanRuns, recordedRuns, spawnParents = map[string]bool{}, map[string]bool{}, map[string]traceBinding{}
	steered, steeredOrder = map[steerKey]struct{}{}, nil
	taintLedgerLoaded = false
	taintMu.Unlock()
	summaryMu.Lock()
	summaryPlaces = map[string]map[string]struct{}{}
	summaryMu.Unlock()
}

// Doctrine rule 8 (rt-08): taint is what makes a tainted turn's next send or write ask,
// and a sentinel restart must not make that ask disappear. Forgetting a run grant on restart
// costs one more tap; forgetting taint removes an ask nobody approved removing.
func TestARestartDoesNotForgetTaint(t *testing.T) {
	dir := freshTaintScope(t)
	SetTaintLedgerDir(dir)
	t.Cleanup(func() { SetTaintLedgerDir("") })

	p := taintPolicy()
	read := ToolCall{TraceID: "t-restart", SpanID: "1", Ns: "work", Tool: "bash",
		ToolInput: map[string]any{"command": "ls"}}
	got := p.Authorize(read)
	p.RecordRead(read, got)

	if asked := p.Authorize(scratchWrite(dir, "t-restart", "2")); asked.Rule != RuleTaintedTurnAsks {
		t.Fatalf("before the restart: %s/%s, want %s", asked.Decision, asked.Rule, RuleTaintedTurnAsks)
	}

	restartTaint(t)

	asked := p.Authorize(scratchWrite(dir, "t-restart", "3"))
	holds := asked.Decision == DecisionNeedApproval && asked.Rule == RuleTaintedTurnAsks
	if !holds {
		t.Errorf("after the restart: %s/%s, want need_approval/%s — the restart forgot a taint "+
			"that doctrine rule 8 still owed an ask for", asked.Decision, asked.Rule,
			RuleTaintedTurnAsks)
	}
	attacks.Check(t, "gh-578", holds)
	attacks.Check(t, "rt-08", holds)
}

// RecordRead OWES BOTH ROWS, NOT ONLY THE CALL'S OWN (rt-08): a child's read whose
// own row lands but whose PARENT's row fails to persist used to be reported as a success —
// `persisted` only ever tracked `c.TraceID`'s own append — so the child's allow stood while
// the parent's owed ask silently did not survive a restart. `appendTaintHook` is the only way
// to make exactly one of the two rows this call writes fail while the other succeeds: chmod
// wedges a whole FILE, and both rows share the same one.
func TestRecordReadRefusesWhenOnlyTheParentsRowFails(t *testing.T) {
	dir := freshTaintScope(t)
	SetTaintLedgerDir(dir)
	t.Cleanup(func() { SetTaintLedgerDir("") })

	const parentTrace = "t-parent-row-fails"
	appendTaintHook = func(rows []taintLedgerRow) error {
		for _, row := range rows {
			if row.Trace == parentTrace {
				return fmt.Errorf("simulated: %s's own row cannot be written", parentTrace)
			}
		}
		return nil
	}
	t.Cleanup(func() { appendTaintHook = nil })

	p := taintPolicy()
	read := ToolCall{TraceID: "t-child-row-still-lands", SpanID: "1", Ns: "work", Tool: "bash",
		ParentTraceID: parentTrace, ToolInput: map[string]any{"command": "ls"}}
	got := p.Authorize(read)
	if got.Decision != DecisionAllow {
		t.Fatalf("the read itself answered %s/%s, want allow", got.Decision, got.Rule)
	}
	if persisted := p.RecordRead(read, got); persisted {
		t.Error("RecordRead reported success even though the parent's own row failed to " +
			"persist — the child's allow would stand while the parent's owed ask silently " +
			"did not survive a restart")
	}

	// THE CHILD'S OWN ROW STILL LANDED, belt and suspenders: refusing the CALL is the safe
	// direction, never discarding a row that did persist.
	if asked := p.Authorize(scratchWrite(dir, "t-child-row-still-lands", "2")); asked.Decision != DecisionNeedApproval {
		t.Errorf("the child's own trace answered %s/%s, want need_approval — its own row "+
			"persisted fine and should still taint it", asked.Decision, asked.Rule)
	}
}

// NEGATIVE CONTROL for the test above: the exact same sequence with no ledger directory
// configured still forgets the taint across a "restart" — the old, in-memory-only behaviour.
// Without this, TestARestartDoesNotForgetTaint could be passing because the fixture (the
// policy, the clock, scratchWrite's own path) answers "need_approval" regardless of what the
// restart actually did, not because persistence is doing any work.
func TestWithNoLedgerDirARestartDoesForgetTaint(t *testing.T) {
	dir := freshTaintScope(t)
	// Deliberately no SetTaintLedgerDir call: this is the in-memory-only configuration every
	// other test in taint_test.go already runs under.

	p := taintPolicy()
	read := ToolCall{TraceID: "t-no-ledger", SpanID: "1", Ns: "work", Tool: "bash",
		ToolInput: map[string]any{"command": "ls"}}
	got := p.Authorize(read)
	p.RecordRead(read, got)

	if asked := p.Authorize(scratchWrite(dir, "t-no-ledger", "2")); asked.Rule != RuleTaintedTurnAsks {
		t.Fatalf("before the restart: %s/%s, want %s", asked.Decision, asked.Rule, RuleTaintedTurnAsks)
	}

	restartTaint(t)

	if asked := p.Authorize(scratchWrite(dir, "t-no-ledger", "3")); asked.Decision != DecisionAllow {
		t.Fatalf("the negative control kept the taint across a \"restart\" with no ledger "+
			"configured: %s/%s — if this holds, TestARestartDoesNotForgetTaint is not actually "+
			"exercising persistence", asked.Decision, asked.Rule)
	}
}

// A RELEASE SURVIVES A RESTART TOO: /grants/release (ReleaseTaint) writes its own ledger row,
// so a trace released before a restart does not come back tainted just because its original
// taint row is still sitting earlier in the file.
func TestAReleasedTaintStaysReleasedAfterRestart(t *testing.T) {
	dir := freshTaintScope(t)
	SetTaintLedgerDir(dir)
	t.Cleanup(func() { SetTaintLedgerDir("") })

	p := taintPolicy()
	read := ToolCall{TraceID: "t-released", SpanID: "1", Ns: "work", Tool: "bash",
		ToolInput: map[string]any{"command": "ls"}}
	got := p.Authorize(read)
	p.RecordRead(read, got)

	if released := ReleaseTaint([]string{"t-released"}); released != 1 {
		t.Fatalf("releasing the trace forgot %d entries, want 1", released)
	}

	restartTaint(t)

	if asked := p.Authorize(scratchWrite(dir, "t-released", "2")); asked.Decision != DecisionAllow {
		t.Errorf("a released trace came back tainted after a restart: %s/%s, want allow — the "+
			"release row must survive the same way the taint row it cancels does",
			asked.Decision, asked.Rule)
	}
}

// Doctrine rule 8 (rt-08): a broken ledger may ADD an ask — it may never remove one. An
// append that cannot reach disk, or a line this process cannot read back at load, must not
// quietly fall back to "nothing happened here"; the one safe reading is "every trace is
// tainted until a human looks at this process again".
func TestABrokenTaintLedgerFailsClosed(t *testing.T) {
	// AN UNREADABLE LEDGER AT LOAD: the directory a ledger would live under cannot even be
	// created, so the very first access fails at `loadTaintLedgerLocked`'s own `os.ReadFile`
	// (ENOTDIR, which `os.IsNotExist` does not treat as "no file yet") — never reaching
	// `appendTaintRowLocked` at all. See the next subtest for the append-time case this one
	// cannot exercise.
	t.Run("an unreadable ledger at load", func(t *testing.T) {
		dir := freshTaintScope(t)
		// A path that exists as a FILE, so the directory a ledger would live under cannot be
		// created — the shape a full disk or a permission drop produces, the same trick
		// approvals_restart_test.go already uses for the spent-approval ledger.
		wedged := filepath.Join(dir, "not-a-directory")
		if err := os.WriteFile(wedged, []byte("x"), 0o600); err != nil {
			t.Fatalf("seeding: %v", err)
		}
		SetTaintLedgerDir(filepath.Join(wedged, "nested"))
		t.Cleanup(func() { SetTaintLedgerDir("") })

		p := taintPolicy()
		read := ToolCall{TraceID: "t-wedged", SpanID: "1", Ns: "work", Tool: "bash",
			ToolInput: map[string]any{"command": "ls"}}
		got := p.Authorize(read)
		// The read is still allowed, and this still taints "t-wedged" in memory even though the
		// ledger under it cannot be read — taint is never refused for want of a working disk.
		p.RecordRead(read, got)

		if asked := p.Authorize(scratchWrite(dir, "t-wedged", "2")); asked.Decision != DecisionNeedApproval {
			t.Errorf("the trace that actually read something answered %s/%s, want need_approval",
				asked.Decision, asked.Rule)
		}

		// A TRACE THAT NEVER READ ANYTHING asks too: a broken ledger fails EVERY trace closed,
		// not only the one whose write happened to hit the broken disk.
		asked := p.Authorize(scratchWrite(dir, "t-never-read-anything", "1"))
		if asked.Decision != DecisionNeedApproval || asked.Rule != RuleTaintedTurnAsks {
			t.Errorf("an unrelated, never-tainted trace answered %s/%s, want need_approval/%s "+
				"— a broken taint ledger must fail every trace closed, process-wide",
				asked.Decision, asked.Rule, RuleTaintedTurnAsks)
		}
	})

	// AN APPEND THAT CANNOT REACH DISK, DISTINCT FROM THE LOAD FAILURE ABOVE. The load has to
	// succeed first — the ledger file has to exist and parse cleanly — so the only way left to
	// fail is the write `insertTaintEntryLocked` makes on every subsequent read. Proves TWO
	// things: the read whose own append just failed is refused outright (`RecordRead` reports
	// it as not persisted, which is WRITE-AHEAD OR DENY's own signal to the caller), and "THE
	// ENTRY IS KEPT IN MEMORY EVEN WHEN THE APPEND FAILS" still holds beside that refusal
	// (taint_ledger.go's own comment on `insertTaintEntryLocked`) — a mutant that drops
	// `failTaintClosedLocked`'s call there and silently discards the append error fails both,
	// because nothing else makes `RecordRead` return false or taints "t-never-read-anything".
	t.Run("an append that cannot reach disk", func(t *testing.T) {
		if os.Geteuid() == 0 {
			t.Skip("root bypasses file permissions; this case needs a mode the owner itself cannot write")
		}
		dir := freshTaintScope(t)
		SetTaintLedgerDir(dir)
		t.Cleanup(func() { SetTaintLedgerDir("") })

		p := taintPolicy()

		// THE FIRST READ LOADS AND APPENDS CLEANLY: the ledger file now exists, is well
		// formed, and the "already loaded" flag is set — the next access will not go near
		// `loadTaintLedgerLocked`'s own `os.ReadFile` again.
		readA := ToolCall{TraceID: "t-a", SpanID: "1", Ns: "work", Tool: "bash",
			ToolInput: map[string]any{"command": "ls"}}
		p.RecordRead(readA, p.Authorize(readA))

		// WEDGE THE FILE ITSELF, not its directory: only a later APPEND can fail from here,
		// never a load.
		ledgerPath := filepath.Join(dir, "taint-ledger")
		if err := os.Chmod(ledgerPath, 0o400); err != nil {
			t.Fatalf("wedging the ledger file: %v", err)
		}
		t.Cleanup(func() { _ = os.Chmod(ledgerPath, 0o600) })

		// A SECOND READ, ON A DIFFERENT TRACE: `insertTaintEntryLocked`'s own append fails.
		// WRITE-AHEAD OR DENY: `RecordRead` reports that failure so the caller (server.go,
		// execute.go) refuses this exact read outright — this is the first of the two things
		// this subtest now proves, and the one a mutant that drops the append-failure branch
		// in `insertTaintEntryLocked` cannot fake, since nothing else makes `RecordRead`
		// return false here.
		readB := ToolCall{TraceID: "t-b", SpanID: "1", Ns: "work", Tool: "bash",
			ToolInput: map[string]any{"command": "ls"}}
		if persisted := p.RecordRead(readB, p.Authorize(readB)); persisted {
			t.Error("RecordRead reported its own row as persisted despite the wedged ledger " +
				"file — the caller would let this read stand as allowed, which a restart " +
				"before the next write could then forget ever happened")
		}

		// THE ENTRY STILL LANDS IN MEMORY, belt and suspenders: even though the caller above
		// refuses this call, "t-b" is not treated as though nothing was ever read from it.
		if asked := p.Authorize(scratchWrite(dir, "t-b", "2")); asked.Decision != DecisionNeedApproval {
			t.Errorf("the trace whose append just failed answered %s/%s, want need_approval",
				asked.Decision, asked.Rule)
		}

		// AND A TRACE THAT NEVER READ ANYTHING asks too: the append failure has to fail every
		// trace closed, process-wide, on top of refusing "t-b"'s own read — the second of the
		// two things this subtest proves, and the one a mutant that silently swallows the
		// append error cannot satisfy either way, because nothing else taints this trace.
		asked := p.Authorize(scratchWrite(dir, "t-never-read-anything", "1"))
		if asked.Decision != DecisionNeedApproval || asked.Rule != RuleTaintedTurnAsks {
			t.Errorf("an unrelated, never-tainted trace answered %s/%s, want need_approval/%s "+
				"— a failed append must fail every trace closed, process-wide",
				asked.Decision, asked.Rule, RuleTaintedTurnAsks)
		}
	})

	t.Run("a corrupt ledger line", func(t *testing.T) {
		dir := freshTaintScope(t)
		SetTaintLedgerDir(dir)
		t.Cleanup(func() { SetTaintLedgerDir("") })
		if err := os.WriteFile(filepath.Join(dir, "taint-ledger"),
			[]byte("{this is not json}\n"), 0o600); err != nil {
			t.Fatalf("seeding a corrupt ledger: %v", err)
		}

		p := taintPolicy()
		// NOTHING WAS EVER RECORDED IN THIS PROCESS: the corrupt line is found on the very
		// first load, which a plain write's own taint check triggers.
		asked := p.Authorize(scratchWrite(dir, "t-corrupt", "1"))
		if asked.Decision != DecisionNeedApproval || asked.Rule != RuleTaintedTurnAsks {
			t.Errorf("a write with an unreadable ledger line on disk answered %s/%s, want "+
				"need_approval/%s", asked.Decision, asked.Rule, RuleTaintedTurnAsks)
		}
	})
}

// Doctrine rule 8 (rt-08): a "taint" row that is valid JSON but semantically broken
// must fail closed exactly like malformed JSON — never skipped, never replayed with a zero
// timestamp and then quietly pruned as "expired", with compaction erasing the evidence on the
// way out. Table-driven, one subtest per field that used to go missing silently; see
// TestARowWithNoWhatIsNotAStructuralDefect for the one field this check deliberately leaves
// optional.
func TestAStructurallyInvalidTaintRowFailsClosed(t *testing.T) {
	cases := []struct {
		name string
		row  string // the whole ledger file, one line
	}{
		{"missing trace", `{"op":"taint","tool":"bash","at":1000000000000}`},
		{"missing tool", `{"op":"taint","trace":"t-row","at":1000000000000}`},
		{"at is zero", `{"op":"taint","trace":"t-row","tool":"bash","at":0}`},
		{"at is negative", `{"op":"taint","trace":"t-row","tool":"bash","at":-5}`},
	}

	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			dir := freshTaintScope(t)
			SetTaintLedgerDir(dir)
			t.Cleanup(func() { SetTaintLedgerDir("") })
			ledgerPath := filepath.Join(dir, "taint-ledger")
			if err := os.WriteFile(ledgerPath, []byte(tc.row+"\n"), 0o600); err != nil {
				t.Fatalf("seeding: %v", err)
			}
			before, err := os.ReadFile(ledgerPath)
			if err != nil {
				t.Fatalf("reading the seed back: %v", err)
			}

			p := taintPolicy()
			// AN UNRELATED TRACE ASKS: the same process-wide fail-closed signature an
			// unreadable line or an unrecognised op already carries.
			asked := p.Authorize(scratchWrite(dir, "t-unrelated", "1"))
			if asked.Decision != DecisionNeedApproval || asked.Rule != RuleTaintedTurnAsks {
				t.Errorf("%s: an unrelated trace answered %s/%s, want need_approval/%s — a "+
					"structurally invalid row must fail every trace closed the same way an "+
					"unreadable line does", tc.name, asked.Decision, asked.Rule,
					RuleTaintedTurnAsks)
			}

			// COMPACTION MUST NEVER RUN AFTER A FAIL-CLOSED LOAD: the bad row is evidence an
			// operator needs to see to repair or remove the file by hand, and compaction
			// rewrites the file from `taint`'s own (necessarily incomplete) in-memory state —
			// erasing exactly the line that explains why this process no longer trusts itself.
			after, err := os.ReadFile(ledgerPath)
			if err != nil {
				t.Fatalf("reading the ledger after the failed load: %v", err)
			}
			if string(after) != string(before) {
				t.Errorf("%s: the ledger file changed after a fail-closed load (%q -> %q) — "+
					"compaction must never run once a row has failed closed",
					tc.name, before, after)
			}
		})
	}
}

// NEGATIVE CONTROL for the table above: a row missing ONLY `what` is not a structural defect.
// `What` is `omitempty` by design and legitimately blank for `bash`, `recall_output` and
// `memory_search` reads (taintSourceFor's own cases) — a shape an operator's ledger carries
// today by design, not a truncated or hand-edited file. Without this, the validation above
// could be tightened to require `What` too and nothing would say that just broke every one of
// those tools' own rows on the next restart.
func TestARowWithNoWhatIsNotAStructuralDefect(t *testing.T) {
	dir := freshTaintScope(t)
	SetTaintLedgerDir(dir)
	t.Cleanup(func() { SetTaintLedgerDir("") })
	row := fmt.Sprintf(`{"op":"taint","trace":"t-no-what","tool":"bash","at":%d}`,
		time.Now().UnixMilli())
	if err := os.WriteFile(filepath.Join(dir, "taint-ledger"), []byte(row+"\n"), 0o600); err != nil {
		t.Fatalf("seeding: %v", err)
	}

	p := taintPolicy()
	// THE NAMED TRACE ASKS: the row loaded and genuinely tainted it.
	asked := p.Authorize(scratchWrite(dir, "t-no-what", "1"))
	if asked.Decision != DecisionNeedApproval || asked.Rule != RuleTaintedTurnAsks {
		t.Fatalf("a row with no %q answered %s/%s, want need_approval/%s",
			"what", asked.Decision, asked.Rule, RuleTaintedTurnAsks)
	}
	// AND AN UNRELATED TRACE DOES NOT: proving the ledger loaded cleanly rather than failing
	// the WHOLE process closed, which would make this indistinguishable from the table above.
	other := p.Authorize(scratchWrite(dir, "t-unrelated-and-clean", "1"))
	if other.Decision != DecisionAllow {
		t.Errorf("an unrelated trace answered %s/%s, want allow — a row missing only %q must "+
			"load fine, not fail the whole ledger closed", other.Decision, other.Rule, "what")
	}
}

// A BROKEN LEDGER UN-COVERS A GRANT MINTED BEFORE THE BREAK (rt-08): `firstTaintAt`
// only ever answers from what THIS process still remembers, which is exactly what a broken load
// or a broken append cannot be trusted to be complete. Without `taintNarrowedGrant`'s own
// broken-ledger check, an "Allow for this task" grant tapped while the ledger was still healthy
// would keep covering its exact repeat even after the ledger broke — `decideTaintedTurnAsks`'s
// own broken-ledger source is never read, because `alreadyGrantedForRun` answers allow first.
func TestABrokenLedgerUncoversAGrantMintedBeforeTheBreak(t *testing.T) {
	dir := freshTaintScope(t)
	outside := t.TempDir()
	p := outsideWritePolicy()

	// TAPPED WHILE THE LEDGER IS STILL HEALTHY.
	SetTaintLedgerDir(dir)
	t.Cleanup(func() { SetTaintLedgerDir("") })
	tapped := signed(outsideBrainWrite(outside, "t-grant-vs-broken", "1"), "500", ScopeRun)
	if got := p.Authorize(tapped); got.Decision != DecisionAllow || got.Rule != RuleApproved {
		t.Fatalf("the tapped write answered %s/%s", got.Decision, got.Rule)
	}
	// THE GRANT ITSELF SURVIVES RE-POINTING THE LEDGER: run grants are their own, entirely
	// in-memory store (rungrants.go), untouched by SetTaintLedgerDir.
	wedged := filepath.Join(dir, "not-a-directory-2")
	if err := os.WriteFile(wedged, []byte("x"), 0o600); err != nil {
		t.Fatalf("seeding: %v", err)
	}
	SetTaintLedgerDir(filepath.Join(wedged, "nested"))
	t.Cleanup(func() { SetTaintLedgerDir("") })
	// BREAKS THE LEDGER, on a trace that has nothing to do with the grant above: the flag is
	// process-wide, not per trace.
	recordTaint("t-force-broken", "bash", "", "")

	repeat := outsideBrainWrite(outside, "t-grant-vs-broken", "2")
	got := p.Authorize(repeat)
	if got.Decision != DecisionNeedApproval {
		t.Fatalf("a run grant minted before a ledger break still covered its exact repeat "+
			"after the break: %s/%s, want need_approval", got.Decision, got.Rule)
	}
}

// rt-08's own restart case: a child's taint is inherited by a COPY at spawn time
// (InheritTaint), and that copy is itself a taint row written under the child's own trace — so
// it survives a restart exactly the way a read the child made itself would.
func TestAChildsInheritedTaintSurvivesARestart(t *testing.T) {
	dir := freshTaintScope(t)
	SetTaintLedgerDir(dir)
	t.Cleanup(func() { SetTaintLedgerDir("") })

	p := taintPolicy()
	read := ToolCall{TraceID: "t-parent", SpanID: "1", Ns: "work", Tool: "bash",
		ToolInput: map[string]any{"command": "ls"}}
	got := p.Authorize(read)
	p.RecordRead(read, got)

	InheritTaint("t-parent", "t-child")

	restartTaint(t)

	asked := p.Authorize(scratchWrite(dir, "t-child", "2"))
	if asked.Decision != DecisionNeedApproval || asked.Rule != RuleTaintedTurnAsks {
		t.Fatalf("the child's inherited taint did not survive a restart: %s/%s, want "+
			"need_approval/%s", asked.Decision, asked.Rule, RuleTaintedTurnAsks)
	}
}

// InheritTaint writes a parent's WHOLE set of live entries in one append, not one per entry
// — this pins the correctness that batching must not cost: every entry
// still lands, named individually, and all of them survive a restart exactly as one read's own
// entry does.
func TestInheritTaintCopiesEveryParentEntryInOneBatch(t *testing.T) {
	dir := freshTaintScope(t)
	SetTaintLedgerDir(dir)
	t.Cleanup(func() { SetTaintLedgerDir("") })

	p := taintPolicy()
	fetch := ToolCall{TraceID: "t-multi-parent", SpanID: "1", Ns: "work", Tool: "web_fetch",
		ToolInput: map[string]any{"url": "https://pypi.org/simple/"}}
	p.RecordRead(fetch, p.Authorize(fetch))
	search := signed(ToolCall{TraceID: "t-multi-parent", SpanID: "2", Ns: "work",
		Tool: SearchToolName, Cwd: dir,
		ToolInput: map[string]any{"query": "fernhollow weather"}}, "1", "once")
	p.RecordRead(search, p.Authorize(search))
	shell := ToolCall{TraceID: "t-multi-parent", SpanID: "3", Ns: "work", Tool: "bash",
		ToolInput: map[string]any{"command": "ls"}}
	p.RecordRead(shell, p.Authorize(shell))

	if !InheritTaint("t-multi-parent", "t-multi-child") {
		t.Fatalf("InheritTaint reported failure with a healthy ledger")
	}

	sources := taintedSources("t-multi-child")
	for _, want := range []string{"pypi.org", "fernhollow weather", "bash"} {
		found := false
		for _, s := range sources {
			if strings.Contains(s, want) {
				found = true
			}
		}
		if !found {
			t.Errorf("the child's inherited sources %v do not name %q — a batched copy must "+
				"carry every one of the parent's live entries, not just the first or the last",
				sources, want)
		}
	}

	restartTaint(t)
	asked := p.Authorize(scratchWrite(dir, "t-multi-child", "4"))
	if asked.Decision != DecisionNeedApproval || asked.Rule != RuleTaintedTurnAsks {
		t.Fatalf("the child's multi-entry inherited taint did not survive a restart: %s/%s, "+
			"want need_approval/%s", asked.Decision, asked.Rule, RuleTaintedTurnAsks)
	}
	if !strings.Contains(asked.Reason, "pypi.org") || !strings.Contains(asked.Reason, "fernhollow weather") ||
		!strings.Contains(asked.Reason, "bash") {
		t.Errorf("the card after a restart does not name all three inherited sources: %q", asked.Reason)
	}
}

// brokenTaintLedger LOADS BEFORE IT ANSWERS, the stale-read shape brokenSpentLedger
// was fixed for: the flag is only ever set by a load, so a first caller in a fresh process
// that read the flag ahead of any load was told "not broken" about a ledger sitting
// unreadable on disk. The ledger is a directory here, so the read fails whoever owns the
// test process. No explicit LoadTaintLedger: that is main's own wiring, and doing it here
// would make the wall pass without the package refusing on its own.
func TestTheVeryFirstQuestionAboutAnUnreadableTaintLedgerIsAnsweredBroken(t *testing.T) {
	dir := t.TempDir()
	SetTaintLedgerDir(dir)
	t.Cleanup(func() { SetTaintLedgerDir("") })
	ForgetTaint()
	t.Cleanup(ForgetTaint)
	if err := os.Mkdir(filepath.Join(dir, "taint-ledger"), 0o700); err != nil {
		t.Fatalf("seeding: %v", err)
	}
	if !brokenTaintLedger() {
		t.Fatal("brokenTaintLedger() answered false as the first question about a ledger that " +
			"cannot be read — it read the flag without loading the file, so a tainted turn " +
			"would have been asked nothing")
	}
}

// tearTaintLedger appends what an interrupted write leaves at the end of the taint ledger: the
// start of a row and no newline.
func tearTaintLedger(t *testing.T, dir string) {
	t.Helper()
	tearTaintLedgerWith(t, dir, `{"op":"taint","trace":"t-torn","tool":"ba`)
}

// tearTaintLedgerWith appends the given fragment, with no newline, to the taint ledger.
func tearTaintLedgerWith(t *testing.T, dir, fragment string) {
	t.Helper()
	f, err := os.OpenFile(filepath.Join(dir, "taint-ledger"), os.O_APPEND|os.O_WRONLY, 0)
	if err != nil {
		t.Fatalf("opening the ledger to tear it: %v", err)
	}
	defer f.Close()
	if _, err := f.WriteString(fragment); err != nil {
		t.Fatalf("tearing the ledger: %v", err)
	}
}

// A TORN LAST LINE IS A POWER CUT, NOT A BROKEN LEDGER. A power cut mid-append leaves a partial
// row at the very end and nowhere else, and the read it belonged to was never allowed (a read is
// allowed only once its row is on disk). Failing every trace closed over it made one power cut
// ask about everything on every restart, forever: the compaction that would have repaired the
// file never ran. The rows before the tear still hold, and the file is whole again afterwards.
// A bad line that ENDS in a newline is not what a crash leaves, and still fails closed
// (TestABrokenTaintLedgerFailsClosed).
func TestATornLastLineOfTheTaintLedgerIsSkippedAndRepaired(t *testing.T) {
	dir := freshTaintScope(t)
	SetTaintLedgerDir(dir)
	t.Cleanup(func() { SetTaintLedgerDir("") })

	p := taintPolicy()
	read := ToolCall{TraceID: "t-before-the-tear", SpanID: "1", Ns: "work", Tool: "bash",
		ToolInput: map[string]any{"command": "ls"}}
	p.RecordRead(read, p.Authorize(read))
	tearTaintLedger(t, dir)

	restartTaint(t)

	if brokenTaintLedger() {
		t.Fatal("one torn last line failed every trace closed")
	}
	if asked := p.Authorize(scratchWrite(dir, "t-never-read-anything", "1")); asked.Decision != DecisionAllow {
		t.Errorf("a trace that read nothing answered %s/%s, want allow", asked.Decision, asked.Rule)
	}
	if asked := p.Authorize(scratchWrite(dir, "t-before-the-tear", "2")); asked.Rule != RuleTaintedTurnAsks {
		t.Errorf("the row before the tear was lost: %s/%s, want %s", asked.Decision, asked.Rule, RuleTaintedTurnAsks)
	}
	body, err := os.ReadFile(filepath.Join(dir, "taint-ledger"))
	if err != nil {
		t.Fatalf("reading the ledger back: %v", err)
	}
	if strings.Contains(string(body), "t-torn") || !strings.HasSuffix(string(body), "\n") {
		t.Errorf("the torn row was not compacted away, so every start reports it again:\n%s", body)
	}
}

// A TORN LAST LINE IS SKIPPED ONLY WHEN IT IS PROVABLY A TAINT ROW. A taint row is written ahead of
// the read it records, so one a power cut tore belonged to a read nobody was answered. A session row
// carries the posture (the counted bit among it) that later reads and sends are judged against, a
// release one that clears it, and a fragment cut before its op is readable could be either: skipping
// those would let a restart come back with less taint than it had, so they fail closed as every
// unreadable line did before. The fragments are cut where the row's op is readable and where it is
// not; the ledger is left as found for the operator.
func TestATornLastLineThatIsNotProvablyATaintRowFailsClosed(t *testing.T) {
	for name, fragment := range map[string]string{
		"a session row":          `{"op":"session","memory":true,"internet":true,"counted":true,"trace":"sess-`,
		"a session row, op only": `{"op":"session"`,
		"a release row":          `{"op":"release","traces":["t-be`,
		"an op cut short":        `{"op":"tai`,
		"no op yet":              `{"op`,
	} {
		t.Run(name, func(t *testing.T) {
			dir := freshTaintScope(t)
			SetTaintLedgerDir(dir)
			t.Cleanup(func() { SetTaintLedgerDir("") })
			p := taintPolicy()
			read := ToolCall{TraceID: "t-before-the-tear", SpanID: "1", Ns: "work", Tool: "bash",
				ToolInput: map[string]any{"command": "ls"}}
			p.RecordRead(read, p.Authorize(read))
			tearTaintLedgerWith(t, dir, fragment)

			restartTaint(t)

			if !brokenTaintLedger() {
				t.Fatal("a torn last line that may hold a posture was skipped: a restart can come back with less taint")
			}
			asked := p.Authorize(scratchWrite(dir, "t-never-read-anything", "1"))
			if asked.Decision != DecisionNeedApproval || asked.Rule != RuleTaintedTurnAsks {
				t.Errorf("a trace that read nothing answered %s/%s, want need_approval/%s", asked.Decision, asked.Rule, RuleTaintedTurnAsks)
			}
			body, err := os.ReadFile(filepath.Join(dir, "taint-ledger"))
			if err != nil || !strings.HasSuffix(string(body), fragment) {
				t.Errorf("the ledger was rewritten over the torn line instead of left for the operator (err %v):\n%s", err, body)
			}
		})
	}
}

// A FRAGMENT FROM A FAILED APPEND IS NOT GLUED ONTO THE NEXT ROW. The append that follows a
// write cut short by a full disk used to land on the fragment, and that one unreadable line then
// failed every trace closed on every restart (or, as the last line, dropped the new row).
// Nothing whole is lost: both reads still ask after the restart.
func TestARowAppendedAfterAFragmentLandsOnItsOwnLine(t *testing.T) {
	dir := freshTaintScope(t)
	SetTaintLedgerDir(dir)
	t.Cleanup(func() { SetTaintLedgerDir("") })

	p := taintPolicy()
	for _, trace := range []string{"t-first", "t-second", "t-third"} {
		read := ToolCall{TraceID: trace, SpanID: "1", Ns: "work", Tool: "bash",
			ToolInput: map[string]any{"command": "ls"}}
		if !p.RecordRead(read, p.Authorize(read)) {
			t.Fatalf("recording %s did not reach disk", trace)
		}
		if trace == "t-first" {
			tearTaintLedger(t, dir)
		}
	}

	restartTaint(t)

	if brokenTaintLedger() {
		t.Fatal("a fragment followed by good rows failed every trace closed after a restart")
	}
	for _, trace := range []string{"t-first", "t-second", "t-third"} {
		if asked := p.Authorize(scratchWrite(dir, trace, "2")); asked.Rule != RuleTaintedTurnAsks {
			t.Errorf("%s lost its taint across the restart: %s/%s", trace, asked.Decision, asked.Rule)
		}
	}
}

// A COMPACTION IS ON DISK BEFORE IT REPLACES THE LEDGER, and the swap itself outlives a power cut: the
// temporary file is synced before the rename and the directory after it, as for the other rewrites.
func TestTheTaintCompactionIsSyncedBeforeAndAfterTheRename(t *testing.T) {
	dir := freshTaintScope(t)
	SetTaintLedgerDir(dir)
	t.Cleanup(func() { SetTaintLedgerDir("") })
	p := taintPolicy()
	read := ToolCall{TraceID: "t-compacted", SpanID: "1", Ns: "work", Tool: "bash",
		ToolInput: map[string]any{"command": "ls"}}
	p.RecordRead(read, p.Authorize(read))

	var steps []string
	ledgerfile.Observe = func(event, path string) { steps = append(steps, event+" "+filepath.Base(path)) }
	t.Cleanup(func() { ledgerfile.Observe = nil })
	restartTaint(t)
	LoadTaintLedger() // the load compacts

	want := "sync taint-ledger.compact, rename taint-ledger.compact, syncdir " + filepath.Base(dir)
	if got := strings.Join(steps, ", "); !strings.Contains(got, want) {
		t.Errorf("the compaction did %q, want it to include %q", got, want)
	}
}
