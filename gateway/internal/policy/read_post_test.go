package policy

import (
	"errors"
	"strings"
	"testing"

	"openassist/gateway/internal/attacks"
)

// A POST IS ACCEPTED FROM THE LEDGER, BY SOURCE (docs/specs/read-leak.md, "How core tells the sentinel"). The text arrives from the agent process, so the sentinel keeps
// it only for a read its own ledger shows this trace (or its session) made: a plugin by the plugins the session read, the notes and
// a shell by what the ledger recorded. Before this a post was accepted only for a plugin, and refused a shell, the notes and a trace with no
// session, which would have hidden a real answer from the model.

// TestEverySourceIsAcceptedFromTheLedger: each counted source is refused before its read is recorded and accepted after, and a read of one source
// is no licence to post another's.
func TestEverySourceIsAcceptedFromTheLedger(t *testing.T) {
	for tool, input := range countedTools {
		t.Run(tool, func(t *testing.T) {
			readSession(t, "ac-1", "ac-chat")
			kind, plugin, _ := countedKind(tool)
			post := ReadPost{Source: kind, Plugin: plugin, Span: "r1", Text: warranty}
			if _, err := RecordReadText("ac-1", post, ReadWordsDefault); err == nil {
				t.Fatalf("%s: a post for a read the ledger does not show was accepted", tool)
			}
			if readRecorded("ac-1") != 0 {
				t.Fatalf("%s: the refused post kept prints", tool)
			}
			sawRead(t, "ac-1", "r1", tool, input)
			if added, err := RecordReadText("ac-1", post, ReadWordsDefault); err != nil || added == 0 {
				t.Fatalf("%s: a post for a read the ledger shows kept %d (%v)", tool, added, err)
			}
			// Another source is not licensed by this one.
			for _, other := range []string{ReadSourceMemory, "connector", ReadSourceShell} {
				if other == kind {
					continue
				}
				if _, err := RecordReadText("ac-1", ReadPost{Source: other, Span: "x", Text: "words enough to make a run"}, ReadWordsDefault); err == nil {
					t.Errorf("a read through %s licensed a post as %s", tool, other)
				}
			}
		})
	}
	attacks.Check(t, "rt-61", !t.Failed())
}

// A TRACE WITH NO SESSION PRINTS: a job's run is bound to none, and its own reads still count and are still checked.
func TestATraceWithNoSessionPrints(t *testing.T) {
	readSession(t, "ns-job", "")
	sawBash(t, "ns-job", "b1")
	if added, err := postShell("ns-job", "b1", warranty); err != nil || added == 0 {
		t.Fatalf("a job's read kept %d prints (%v); ErrAnswerNoSession must not hide it", added, err)
	}
	if !carried("ns-job", "the fan warranty ends on friday") {
		t.Error("the job's own search is not checked against its own read")
	}
	if _, ok := readStores["ns-job"]; !ok {
		t.Error("the trace's prints are not keyed on the trace")
	}
	// Another trace with no session shares nothing with it.
	if carried("ns-other", "the fan warranty ends on friday") {
		t.Error("an unrelated trace matched the job's prints")
	}
}

// AN UNKNOWN SOURCE KEEPS NOTHING: `source` is a closed set, so a made-up one, a plugin named on a source that is not a plugin, a post with
// no span and a chunk over the bound are all refused whole, and none of them leaves a print or a store.
func TestAnUnknownSourceKeepsNothing(t *testing.T) {
	readSession(t, "us-1", "us-chat")
	sawBash(t, "us-1", "b1")
	for name, post := range map[string]ReadPost{
		"a made-up source":              {Source: "page", Span: "b1", Text: warranty},
		"no source":                     {Span: "b1", Text: warranty},
		"a plugin named on a shell":     {Source: ReadSourceShell, Plugin: "time", Span: "b1", Text: warranty},
		"a plugin source with no name":  {Source: ReadSourcePlugin, Span: "b1", Text: warranty},
		"no span":                       {Source: ReadSourceShell, Text: warranty},
		"a chunk over the bound":        {Source: ReadSourceShell, Span: "b1", Text: strings.Repeat("word ", MaxReadChunkBytes/5+10)},
		"a span longer than a call has": {Source: ReadSourceShell, Span: strings.Repeat("s", 300), Text: warranty},
	} {
		if _, err := RecordReadText("us-1", post, ReadWordsDefault); err == nil {
			t.Errorf("%s was accepted", name)
		}
	}
	if got := readRecorded("us-1"); got != 0 {
		t.Errorf("the refused posts kept %d prints", got)
	}
	if _, err := RecordReadText("us-1", ReadPost{Source: "page", Span: "b1", Text: warranty}, ReadWordsDefault); !errors.Is(err, ErrReadSourceUnknown) {
		t.Errorf("an unknown source answered %v", err)
	}
	// The control: the same post with a source of the set is kept.
	if added, err := postShell("us-1", "b1", warranty); err != nil || added == 0 {
		t.Errorf("the control post kept %d (%v)", added, err)
	}
}
