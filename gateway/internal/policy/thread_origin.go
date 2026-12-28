package policy

import (
	"errors"
	"fmt"
	"slices"
	"sync"

	"openassist/gateway/internal/provenance"
)

// WHERE THE WORDS IN A CONVERSATION CAME FROM (provenance P1, P3, P5).
//
// A turn replays the conversation: the owner's earlier messages, the answers, the reports of background tasks. Whose words each is cannot be read
// off the text or off a `role` column, which the agent's half can write, so the console stores a receipt beside each row it wrote (the sentinel
// minted it, provenance.Signer) and the turn presents the rows it is about to replay. The sentinel checks every receipt against the place it sits
// and the text it covers, then:
//
//   - P1: only a verified owner span feeds the owner-words exemption (owner_words.go). Words the console presents again after a restart are
//     the owner's again, and a row that claims to be the owner's with no valid receipt feeds nothing.
//   - P3: a verified child span raises the turn's label when the task read anything: the receipt names the task, so what it read comes up with it
//     (InheritTaint). A task that read nothing reported its brief's words and its model's, which are the chat's own, and raises nothing
//     (report_reads.go). A turn's own join presents its tasks' reports with no receipt; one of this very turn's tasks is judged the same way.
//   - P5: a user row with no valid receipt is demoted. It taints the turn the way a page does (rule 8 asks for what the turn would do next, the
//     session's posture reads as internet), and the verdict tells the caller to hand it to the model as outside data.
//
// UNSIGNED MEANS OUTSIDE. Nothing here promotes a span: no verdict makes text an instruction, and an assistant row with no receipt is the model's
// own words and is not presented at all. The check adds an ask and never removes one.
const (
	// MaxThreadSpans is the most spans one presentation carries; a longer conversation presents its newest.
	MaxThreadSpans = 512

	threadTaintTool = "thread"
	reportTaintTool = "task_report"

	unverifiedMessageWhat = "a message nothing vouches was yours"
	unvouchedReportWhat   = "a task report nothing vouches for"
)

// ErrThreadTooBig answers a presentation over MaxThreadSpans spans.
var ErrThreadTooBig = errors.New("a presentation carries at most 512 spans")

// ErrThreadUnwritable answers a presentation whose taint could not reach the ledger: the caller must not replay what the sentinel could not
// record having been warned of (write-ahead or deny, as for a read).
var ErrThreadUnwritable = errors.New("the taint of this conversation's outside words could not be written")

// ThreadSpan is one row or block of the conversation as the turn will replay it. Role is the row's own (`user`, `assistant`); Kind, Source and
// Receipt are the origin the console stored for it, all empty for a row with none. Trace and Seq are the place the receipt is bound to (the run
// that wrote the row and its position in the thread). SHA256 is the digest of the whole text; Text is the words themselves, sent for an owner span
// only, so the exemption can learn them, and it must hash to SHA256.
//
// Excerpt is the words of a span that has no Text and is a user row or a task's report, as the turn will hand them to the model, cut to their first and last
// half when long (MaxExcerptBytes). It is BOUND TO NOTHING AND TRUSTED FOR NOTHING: never compared with SHA256, never the owner's words, never a reason a verdict
// changes. It can only add prints (future_prints.go), and a print can only add an ask; a lying or missing one is a missed card.
type ThreadSpan struct {
	Role    string
	Trace   string
	Seq     int64
	Kind    string
	Source  string
	Receipt string
	SHA256  string
	Text    string
	Excerpt string
	// Live says the span is a message taken from this run's inbox: its receipt must be bound to this turn's own trace.
	Live bool
}

// PresentThread checks the spans a turn is about to replay and applies P1, P3 and P5 to `trace`. It returns one verdict per span, true where
// the receipt verified. Not enforced (no key, so no signer) answers `enforced` false and does nothing: with no untrusted half there is no
// receipt to check. A trace bound to no session verifies nothing, because a receipt is bound to a session.
func PresentThread(trace string, spans []ThreadSpan) (verdicts []bool, enforced bool, err error) {
	return PresentThreadWords(trace, spans, ReadWordsDefault)
}

// PresentThreadWords is PresentThread with the run length the words of the outside spans are hashed at, the read check's own; 0 (no read check in the policy) keeps
// none of them, as a post of a read's text is kept by no policy without one.
func PresentThreadWords(trace string, spans []ThreadSpan, words int) (verdicts []bool, enforced bool, err error) {
	verdicts, _, enforced, err = PresentThreadReads(trace, spans, words)
	return verdicts, enforced, err
}

// PresentThreadReads is PresentThreadWords that also says whether the presentation raised the turn's label (`raised`): a user row or a report nothing
// vouches for, or the report of a task that read anything (report_reads.go). A report of a task that read nothing raises nothing, and the console's
// own flag for it (`core.loop.threadorigin.admit`) reads this answer rather than judging the spans again.
func PresentThreadReads(trace string, spans []ThreadSpan, words int) (verdicts []bool, raised bool, enforced bool, err error) {
	signer := provenance.New(approvalKey())
	if signer == nil {
		return nil, false, false, nil
	}
	if len(spans) > MaxThreadSpans {
		return nil, false, true, ErrThreadTooBig
	}
	session := SessionOfTrace(trace)
	verdicts = make([]bool, len(spans))
	var unverifiedMessage, unvouchedReport bool
	type report struct{ trace, source string }
	var reports []report
	outside := make([]futureWords, len(spans)) // the words of the spans a future prompt's call is looked up against, by position; empty where a span has none
	for i, sp := range spans {
		span := provenance.Span{Session: session, Trace: sp.Trace, Seq: sp.Seq, Kind: sp.Kind, Source: sp.Source, Text: sp.Text, SHA256: sp.SHA256}
		// A span that names its words and a digest that is not theirs is lying about one of them.
		consistent := sp.Text == "" || sp.SHA256 == "" || (provenance.Span{Text: sp.Text}).Digest() == sp.SHA256
		// A message from the inbox is the owner's only in the run it was sent to: the inbox is a table the agent writes, and a genuine message copied into another run's
		// verifies as a message and restarts that run's budgets for nothing. It is the owner's once there, below.
		here := !sp.Live || sp.Trace == trace
		ok := session != "" && consistent && here && signer.Verify(span, sp.Receipt)
		// A LIVE MESSAGE IS THE OWNER'S ONCE (steer_once.go): a copy of one that verified, in this take or a later one, is a message nothing vouches for.
		if ok && sp.Live && !firstSteer(sp.Trace, sp.Seq) {
			ok = false
		}
		verdicts[i] = ok
		switch {
		case ok && sp.Kind == provenance.KindOwner && sp.Source != provenance.SourceAPI && sp.Text != "":
			RecordOwnerText(session, sp.Text)
		case ok && sp.Kind == provenance.KindChild:
			reports = append(reports, report{sp.Trace, sp.Source})
			outside[i] = futureWords{ReadSourceReport, outsideWordsOf(sp)}
		case sp.Kind == provenance.KindChild && sp.Receipt == "" && ownTask(trace, sp.Trace):
			// A join's report of a task this turn started: the task is known, its title is not, so the card names none.
			reports = append(reports, report{sp.Trace, ""})
			outside[i] = futureWords{ReadSourceReport, outsideWordsOf(sp)}
		case !ok && sp.Role == "user":
			unverifiedMessage = true
			outside[i] = futureWords{ReadSourceThread, outsideWordsOf(sp)}
		case !ok && sp.Kind == provenance.KindChild:
			unvouchedReport = true
			outside[i] = futureWords{ReadSourceReport, outsideWordsOf(sp)}
		}
	}
	keepFuture(trace, withinExcerptBudget(outside), words)
	allWritten := true
	tainted := unverifiedMessage || unvouchedReport
	if unverifiedMessage {
		allWritten = recordTaint(trace, threadTaintTool, unverifiedMessageWhat, "") && allWritten
	}
	if unvouchedReport {
		allWritten = recordTaint(trace, threadTaintTool, unvouchedReportWhat, "") && allWritten
	}
	for _, r := range reports {
		if TaskReadNothing(r.trace) {
			continue
		}
		tainted = true
		what := capForLedger(r.source)
		if what == "" {
			what = "a background task"
		}
		allWritten = recordTaint(trace, reportTaintTool, what, "") && allWritten
		allWritten = InheritTaint(r.trace, trace) && allWritten
	}
	if !allWritten {
		return verdicts, true, true, ErrThreadUnwritable
	}
	return verdicts, tainted, true, nil
}

// outsideWordsOf is the words of a span as it is registered: the words it names (a row may send them whole) or else its excerpt, and none for a span whose words are over the cap.
func outsideWordsOf(sp ThreadSpan) string {
	words := sp.Text
	if words == "" {
		words = sp.Excerpt
	}
	if len(words) > MaxExcerptBytes {
		return ""
	}
	return words
}

// withinExcerptBudget is the spans' words that fit MaxExcerptsBytes, the newest spans first, and in the order they came in. A span left out is not refused: its verdict
// is the receipt's alone.
func withinExcerptBudget(all []futureWords) []futureWords {
	left := MaxExcerptsBytes
	var kept []futureWords
	for i := len(all) - 1; i >= 0; i-- {
		if all[i].text == "" || len(all[i].text) > left {
			continue
		}
		left -= len(all[i].text)
		kept = append(kept, all[i])
	}
	slices.Reverse(kept)
	return kept
}

// LegacySource is the source of the owner receipt the console asks for once, for a row that predates receipts.
const LegacySource = provenance.SourceLegacy

// SummarySource is the source of the `system` receipt a clean run's compaction summary carries.
const SummarySource = "summary"

// cleanRuns is the sentinel's own record of the runs it saw begin (NoteRunBegun): true while nothing has been written against the run, false for good once a taint record of any kind lands on it
// (recordTaint, InheritTaint), so beginning the same trace again does not reopen it. It is a positive set and not the live ledger, because a ledger entry expires at TaintTTL and a turn may run longer.
// The trues are memory only: a restart empties them, and a run that spans one is not in it until it is begun again. The falses are not: every trace that has been tainted has a never-expiring
// `tainted` row in the taint ledger (markNotCleanLocked), replayed into this map at load, so a run tainted before a restart and begun again after it (an approval resumed, a parked task woken,
// `openassist resume`) is still not clean however long ago. One bool per trace begun or tainted since the process started. Guarded by taintMu, with the ledger whose writes close it.
var cleanRuns = map[string]bool{}

// NoteRunBegun is `/turns/begin`'s word that `trace` has started: from here the run is a candidate for a summary receipt until anything taints it, unless its conversation had read before it began (Start clean
// later does not make such a run clean). A trace already noted keeps its answer, one the
// ledger marked tainted (a restart replayed it, aged out or not) never was clean, and so is every run begun while the ledger cannot be trusted: a ledger that could not be read back says nothing
// of what the run read before.
func NoteRunBegun(trace string) {
	if trace == "" {
		return
	}
	taintMu.Lock()
	defer taintMu.Unlock()
	loadTaintLedgerLocked()
	if _, seen := cleanRuns[trace]; !seen {
		// A RUN THAT BEGAN IN A CONVERSATION THAT HAD ALREADY READ IS NOT CLEAN, though it has read nothing itself: it replayed what the conversation fetched, so Start clean later in the run
		// (which lowers the session's posture) must not make its summary signable. "READ" IS ANY FLAG OF THE SESSION'S POSTURE, which is the strict side: a chat that only opened the owner's notes
		// (`memory`, which is not outside text in itself) or counted a read is as unsignable as one that fetched a page, because the posture cannot say whether a note held outside words.
		cleanRuns[trace] = !taintLedgerBroken && len(liveEntriesLocked(trace, runGrantClock().Add(-TaintTTL()).UnixMilli())) == 0 &&
			sessionPosture[SessionKey(boundSessionLocked(trace))].same(sessionFlags{})
	}
}

// MintSummaryReceipt is the receipt a run asks for over the compaction summary it has just written: a `system` receipt bound to the session and the trace the run's capability names, to
// `seq` and to the digest of the summary's text, or "" when neither the run nor its conversation is known clean. CLEAN IS THE SENTINEL'S OWN MEMORY, NOT THE RUN'S OR ITS DATABASE'S: the run began
// where the sentinel saw it (cleanRuns) and nothing from outside has been recorded against it since (a page, a note, a row nothing vouched for, a task's report, a parent's taint), however long ago,
// AND NO TURN OF ITS CONVERSATION HAS EITHER (sessionNeverRead): context is per conversation, so a turn that read nothing still replays what the turn before it fetched, and its summary folds it.
// The ledger must be trustworthy; nothing the run, its database or its summary says of itself is read. The summary then folded no outside words that the sentinel knows of, and a replay need not taint
// on it. `enforced` is false where there is no key, and the answer there is no receipt.
func MintSummaryReceipt(trace string, seq int64, sha256 string) (receipt string, enforced bool) {
	signer := provenance.New(approvalKey())
	if signer == nil {
		return "", false
	}
	session := SessionOfTrace(trace)
	if session == "" || brokenTaintLedger() || !knownClean(trace) || !sessionNeverRead(session) || !takeSummaryPlace(trace, seq, sha256) {
		return "", true
	}
	return signer.Mint(provenance.Span{Session: session, Trace: trace, Seq: seq, Kind: provenance.KindSystem, Source: SummarySource, SHA256: sha256}), true
}

// MaxSummaryReceiptsPerRun is how many compaction summaries one run may have signed: a run compacts when its prompt outgrows the window, a handful of times in the longest, and a door
// that signs any digest the run names without a bound is a signing oracle for the agent's words. A named constant and not a policy key: the owner has no reason to change it.
const MaxSummaryReceiptsPerRun = 16

// summaryPlaces is, per run, the summaries (seq and digest) the sentinel has signed, so a compaction event is signed once and a run's events are counted. MEMORY ONLY, as cleanRuns' trues
// are: a restart empties both, and a run that is begun again after one is a candidate again with a count of none. Guarded by summaryMu.
var (
	summaryMu     sync.Mutex
	summaryPlaces = map[string]map[string]struct{}{}
)

// takeSummaryPlace says whether `trace` may have this summary signed: one it has had signed before always (a retry after a lost answer is the same event, and the MAC is the same), a new one
// while the run has places left.
func takeSummaryPlace(trace string, seq int64, sha256 string) bool {
	summaryMu.Lock()
	defer summaryMu.Unlock()
	key := fmt.Sprintf("%d/%s", seq, sha256)
	placed := summaryPlaces[trace]
	if _, again := placed[key]; again {
		return true
	}
	if len(placed) >= MaxSummaryReceiptsPerRun {
		return false
	}
	if placed == nil {
		placed = map[string]struct{}{}
		summaryPlaces[trace] = placed
	}
	placed[key] = struct{}{}
	return true
}

func knownClean(trace string) bool {
	taintMu.Lock()
	defer taintMu.Unlock()
	return cleanRuns[trace]
}

// SignedKind reports whether an origin kind carries a receipt (system, owner, child): the only three, since a label needs a signature only where it raises trust.
func SignedKind(kind string) bool { return provenance.Signed(kind) }

// MintReceipt is the receipt the sentinel gives a span the console is writing, bound by the digest of its text, or "" when there is no key or the kind carries none.
func MintReceipt(session, trace string, seq int64, kind, source, sha256 string) string {
	return provenance.New(approvalKey()).Mint(provenance.Span{Session: session, Trace: trace, Seq: seq, Kind: kind, Source: source, SHA256: sha256})
}

// VerifyReceipt reports whether `receipt` vouches for a span: the console's own question when it shows the thread. It changes nothing.
func VerifyReceipt(session string, sp ThreadSpan) (verified, enforced bool) {
	signer := provenance.New(approvalKey())
	if signer == nil {
		return false, false
	}
	span := provenance.Span{Session: session, Trace: sp.Trace, Seq: sp.Seq, Kind: sp.Kind, Source: sp.Source, Text: sp.Text, SHA256: sp.SHA256}
	return session != "" && signer.Verify(span, sp.Receipt), true
}
