package policy

import (
	"encoding/json"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

// A MODE'S CARD IS CLASSIFIED ON WHAT THE SENTINEL WOULD DO (core/security/modeverdict.py): an ordinary line is not irreversible, a
// line the patterns hold is, and the answer is the chain's own decision and rule.
func TestPreviewSaysWhatAuthorizeWouldAndWhetherTheCallIsIrreversible(t *testing.T) {
	p := testPolicy()
	cases := []struct {
		name, tool, command string
		irreversible        bool
		decision, rule      string
	}{
		{"an ordinary line", "Bash", "ls -la", false, DecisionAllow, RuleAllowed},
		{"a line the patterns hold", "Bash", "git push origin main", true, DecisionNeedApproval, RuleNeedsApproval},
	}
	for _, c := range cases {
		call := ToolCall{Ns: "work", Tool: c.tool, TraceID: "t-1", SpanID: "s-1", ToolInput: map[string]any{"command": c.command}}
		got := p.Preview(call)
		if got.Irreversible != c.irreversible || got.Decision != c.decision || got.Rule != c.rule {
			t.Errorf("%s: Preview = %+v, want irreversible=%v %s/%s", c.name, got, c.irreversible, c.decision, c.rule)
		}
		if d := p.Authorize(call); d.Decision != got.Decision || d.Rule != got.Rule {
			t.Errorf("%s: Authorize answers %s/%s, Preview %s/%s", c.name, d.Decision, d.Rule, got.Decision, got.Rule)
		}
	}
	// An irreversible tool writing a file it cannot place stays irreversible.
	if got := p.Preview(ToolCall{Ns: "work", Tool: "Write", TraceID: "t-1", SpanID: "s-2"}); !got.Irreversible {
		t.Errorf("a Write with no readable path: Preview = %+v, want irreversible", got)
	}
}

// A LINE HELD ONLY FOR CODE THE GATEWAY CANNOT READ SAYS SO (the walk's `python3 -m pip --version` read "Can't be undone"): it stays
// irreversible, so its tap still asks for the password, and `Unread` tells the card to say what is true of it. A line the list names, an edit
// in place, a search that deletes or runs one of those, an archiver given options by its environment and a write to a destination nobody can
// name are not unread, even beside code it cannot read.
func TestPreviewTellsCodeItCannotReadFromALineThatDestroys(t *testing.T) {
	p := testPolicy()
	for command, unread := range map[string]bool{
		"python3 --version && python3 -m pip --version": true,
		"python3 analysis.py":                           true,
		"python3 x.py; rm -rf build":                    false,
		"git push origin main":                          false,
		"sed -i s/a/b/ notes.txt":                       false,
		"find . -name '*.tmp' -delete":                  false,
		"find . -name '*.tmp' -exec rm -f {} \\;":       false,
		"TAR_OPTIONS=--remove-files tar -cf a.tar dir":  false,
		"echo poison > $OUT":                            false,
		"cp payload $DEST":                              false,
		"ls -la":                                        false,
		`c=-c; git clone "$c" core.hooksPath=./h src d`: true,
	} {
		got := p.Preview(ToolCall{Ns: "work", Tool: "bash", TraceID: "t-1", SpanID: "s-1", ToolInput: map[string]any{"command": command}})
		if got.Unread != unread || unread && !got.Irreversible {
			t.Errorf("%q: Preview = %+v, want unread=%v (and irreversible when unread)", command, got, unread)
		}
		// The hold's own reason says the same, so the card's Details does not call a version check irreversible.
		if said := got.Decided().Reason; got.Irreversible && strings.Contains(said, "cannot read") != unread {
			t.Errorf("%q: the hold says %q, want it to say it cannot read the code only when unread=%v", command, said, unread)
		}
	}
}

// THE TAG THE GUARD MINTS OVER A VERDICT IS THE ONE THE CONSOLE VERIFIES (core/security/modeverdict.tag). See the fixture's `why`.
func TestTheVerdictTagIsInLockstepWithTheConsole(t *testing.T) {
	body, err := os.ReadFile(filepath.Join("..", "..", "testdata", "decision-mac.json"))
	if err != nil {
		t.Fatalf("reading the shared fixture: %v", err)
	}
	var fixture struct {
		Key   string `json:"key"`
		Cases []struct {
			Name, Want, Decision, Rule string
			Trace                      string   `json:"trace_id"`
			Span                       string   `json:"span_id"`
			Tool                       string   `json:"tool"`
			Content                    string   `json:"content_sha256"`
			Irreversible               bool     `json:"irreversible"`
			Unread                     bool     `json:"unread"`
			ChatClass                  string   `json:"chat_class"`
			ChatPrefixes               []string `json:"chat_prefixes"`
		} `json:"verdict_cases"`
	}
	if err := json.Unmarshal(body, &fixture); err != nil {
		t.Fatalf("parsing the shared fixture: %v", err)
	}
	if len(fixture.Cases) < 3 {
		t.Fatalf("only %d verdict cases in the shared fixture", len(fixture.Cases))
	}
	t.Setenv(approvalKeyEnv, fixture.Key)
	chatCases := 0
	for _, c := range fixture.Cases {
		v := Preview{Decision: c.Decision, Rule: c.Rule, Irreversible: c.Irreversible, Unread: c.Unread, ChatClass: c.ChatClass, ChatPrefixes: c.ChatPrefixes}
		if got := VerdictMAC(c.Trace, c.Span, c.Tool, c.Content, v); got != c.Want {
			t.Errorf("%s: VerdictMAC = %s, the console verifies %s", c.Name, got, c.Want)
		}
		// THE BUTTON'S WORDS ARE UNDER THE TAG: another class, a prefix more or none, or no offer at all is another tag.
		if c.ChatClass != "" {
			chatCases++
			for _, forged := range []Preview{{ChatClass: "workspace-destroy", ChatPrefixes: c.ChatPrefixes}, {ChatClass: c.ChatClass, ChatPrefixes: append([]string{"rm"}, c.ChatPrefixes...)},
				{ChatClass: c.ChatClass}, {}} {
				forged.Decision, forged.Rule, forged.Irreversible, forged.Unread = c.Decision, c.Rule, c.Irreversible, c.Unread
				if VerdictMAC(c.Trace, c.Span, c.Tool, c.Content, forged) == c.Want {
					t.Errorf("%s: the tag did not change when the chat offer became %q %v", c.Name, forged.ChatClass, forged.ChatPrefixes)
				}
			}
		}
		if v.Unread && VerdictMAC(c.Trace, c.Span, c.Tool, c.Content, Preview{Decision: c.Decision, Rule: c.Rule, Irreversible: true}) == c.Want {
			t.Errorf("%s: the tag did not change when unread did", c.Name)
		}
		v.Irreversible = !v.Irreversible
		if VerdictMAC(c.Trace, c.Span, c.Tool, c.Content, v) == c.Want {
			t.Errorf("%s: the tag did not change when irreversible did", c.Name)
		}
	}
	if chatCases == 0 {
		t.Errorf("no verdict case offers a chat grant")
	}
	t.Setenv(approvalKeyEnv, "")
	if got := VerdictMAC("t", "s", "bash", "ab", Preview{}); got != "" {
		t.Errorf("no key, and a tag was minted anyway: %s", got)
	}
}

// THE WHOLE PATH ACROSS THE TWO LANGUAGES: the fingerprint this gateway recomputes for a call is the one the console computes from the call
// on record, and the tag over it is the one the console verifies (gateway/testdata/verdict-vectors.json).
func TestAVerdictSignedHereVerifiesOverTheConsolesFingerprint(t *testing.T) {
	keyBody, err := os.ReadFile(filepath.Join("..", "..", "testdata", "decision-mac.json"))
	if err != nil {
		t.Fatal(err)
	}
	var keyed struct {
		Key string `json:"key"`
	}
	if err := json.Unmarshal(keyBody, &keyed); err != nil {
		t.Fatal(err)
	}
	body, err := os.ReadFile(filepath.Join("..", "..", "testdata", "verdict-vectors.json"))
	if err != nil {
		t.Fatal(err)
	}
	var vectors struct {
		Cases []struct {
			Name, Want, Decision, Rule, Fingerprint string
			Trace                                   string `json:"trace_id"`
			Span                                    string `json:"span_id"`
			Ns, Tool, Cwd                           string
			Input                                   map[string]any `json:"tool_input"`
			Irreversible                            bool           `json:"irreversible"`
			Unread                                  bool           `json:"unread"`
		} `json:"cases"`
	}
	if err := json.Unmarshal(body, &vectors); err != nil {
		t.Fatal(err)
	}
	if len(vectors.Cases) < 3 {
		t.Fatalf("only %d vectors", len(vectors.Cases))
	}
	t.Setenv(approvalKeyEnv, keyed.Key)
	for _, c := range vectors.Cases {
		call := ToolCall{TraceID: c.Trace, SpanID: c.Span, Ns: c.Ns, Tool: c.Tool, ToolInput: c.Input, Cwd: c.Cwd}
		if got := Fingerprint(call); got != c.Fingerprint {
			t.Errorf("%s: Fingerprint = %s, the console computes %s", c.Name, got, c.Fingerprint)
			continue
		}
		v := Preview{Decision: c.Decision, Rule: c.Rule, Irreversible: c.Irreversible, Unread: c.Unread}
		if got := VerdictMAC(c.Trace, c.Span, c.Tool, Fingerprint(call), v); got != c.Want {
			t.Errorf("%s: VerdictMAC = %s, the console verifies %s", c.Name, got, c.Want)
		}
	}
}
