package policy

import (
	"openassist/gateway/internal/provenance"
)

// MaxFoldedSpans is the most spans one manual summary's range may present: a conversation that folds more is refused (it gets no receipt and its summary replays as outside text), not cut,
// because a range with spans left out is a range nobody checked. A span here is a place and a digest, a few hundred bytes, so the body stays under the door's 2 MiB.
const MaxFoldedSpans = 4096

// MintFoldedSummaryReceipt is the receipt for a compaction summary that no run wrote: a manual /compact, which the console runs and so has neither a capability nor a run ledger. It is a
// `system` receipt over the summary's digest, bound to `session`, to `trace` (the compaction's own run id) and to SUMMARY place 0, exactly the shape a run's summary carries, or "" with the reason.
//
// THE RANGE IS THE CONSOLE'S AND THE AGENT CAN WRITE WHAT THE CONSOLE READ IT FROM, so it is not the whole test: a span that claims to be a person's or a task's (a user row, anything with an origin)
// must verify in this session, no task's report may be among them (a report is outside text whoever vouches for it), and no live inbox span (a manual pass has no run). Then THE SENTINEL'S OWN
// RECORD of the conversation is asked as it is for a run's summary: the posture row (no TTL, replayed at start, lowered only by a release of the session's key: Start clean, and a chat's delete or a task run's end) must say nothing has been read from outside, which also
// covers a page, a note or a shell whose output the range holds as a tool result (no span carries one), and a ledger that cannot be read back signs for nothing. A report or a forged row that no
// turn has presented yet is not in the posture, which is what the range test is for. The assistant's own words carry no origin and are not asked about: they are what the summary is of.
//
// It changes nothing: no taint, no ledger row, no count. `enforced` is false where there is no key. A refusal is a reason in plain words and no receipt, which the console reads as "outside text".
func MintFoldedSummaryReceipt(session, trace, sha256 string, spans []ThreadSpan) (receipt string, enforced bool, why string) {
	signer := provenance.New(approvalKey())
	if signer == nil {
		return "", false, ""
	}
	switch {
	case session == "" || trace == "":
		return "", true, "a summary is bound to the conversation and the run it was written in"
	case len(spans) > MaxFoldedSpans:
		return "", true, "too many spans to check at once"
	case brokenTaintLedger():
		return "", true, "the taint ledger cannot be trusted"
	case !sessionNeverRead(session):
		return "", true, "this conversation has read outside text since it was last started clean"
	}
	for _, sp := range spans {
		if sp.Kind == "" && sp.Role != "user" {
			continue
		}
		if sp.Kind == provenance.KindChild {
			return "", true, "a task's report is among what the summary folded"
		}
		span := provenance.Span{Session: session, Trace: sp.Trace, Seq: sp.Seq, Kind: sp.Kind, Source: sp.Source, Text: sp.Text, SHA256: sp.SHA256}
		consistent := sp.Text == "" || sp.SHA256 == "" || (provenance.Span{Text: sp.Text}).Digest() == sp.SHA256
		if sp.Live || !consistent || !signer.Verify(span, sp.Receipt) {
			return "", true, "a row among what the summary folded is not vouched for"
		}
	}
	return signer.Mint(provenance.Span{Session: session, Trace: trace, Seq: SummarySeq, Kind: provenance.KindSystem, Source: SummarySource, SHA256: sha256}), true, ""
}

// SummarySeq is the place a summary's receipt is bound to within its run: a summary is the run's own and has no row in the thread (core's `SUMMARY_SEQ`).
const SummarySeq = 0
