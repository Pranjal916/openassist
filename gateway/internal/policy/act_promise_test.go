package policy

import (
	"encoding/json"
	"os"
	"strings"
	"testing"
)

// WHAT THE PRODUCT SAYS ACT ASKS ABOUT IS WHAT THIS GATEWAY DOES. The wizard's last step and the composer's foot draw the sentences in
// gateway/testdata/act-promise.json. Each sentence is rebuilt here from its listed clauses, so the words hold no clause the list does not, and
// every clause's calls (at least ten, the reviewers' spellings among them) run through Authorize with the shipped policy. The shell checker is a
// heuristic, so its sentence claims only what it recognises and says it can miss spellings; a clause that cannot be proved is dropped, never kept.

type actCall struct {
	Tool    string         `json:"tool"`
	Command string         `json:"command"`
	Input   map[string]any `json:"input"`
}

type actClause struct {
	Words        string          `json:"words"`
	Want         string          `json:"want"`
	AfterWebRead bool            `json:"after_web_read"`
	ProvedBy     string          `json:"proved_by"`
	SameAs       json.RawMessage `json:"same_as"`
	Calls        []actCall       `json:"calls"`
}

type actSentence struct {
	Name     string      `json:"name"`
	Text     string      `json:"text"`
	ProvedBy string      `json:"proved_by"`
	Lead     string      `json:"lead"`
	Word     string      `json:"word"`
	End      string      `json:"end"`
	Clauses  []actClause `json:"clauses"`
}

type actPromise struct {
	Free      string        `json:"free"`
	Asks      string        `json:"asks"`
	Sentences []actSentence `json:"sentences"`
}

// listed is the sentences' own list form: "a or b", "a, and before b", "a, b, or c".
func listed(words []string, word string) string {
	switch {
	case len(words) == 1:
		return words[0]
	case len(words) == 2 && (word == "and" || word == "or"):
		return words[0] + " " + word + " " + words[1]
	}
	return strings.Join(words[:len(words)-1], ", ") + ", " + word + " " + words[len(words)-1]
}

func (s actSentence) said() string {
	if s.Text != "" {
		return s.Text
	}
	words := make([]string, len(s.Clauses))
	for i, c := range s.Clauses {
		words[i] = c.Words
	}
	return s.Lead + listed(words, s.Word) + s.End
}

func loadActPromise(t *testing.T) (actPromise, map[string]actSentence) {
	t.Helper()
	raw, err := os.ReadFile("../../testdata/act-promise.json")
	if err != nil {
		t.Fatal(err)
	}
	var got actPromise
	if err := json.Unmarshal(raw, &got); err != nil {
		t.Fatal(err)
	}
	by := map[string]actSentence{}
	for _, s := range got.Sentences {
		by[s.Name] = s
	}
	return got, by
}

func TestTheActSentencesAreExactlyTheirListedClauses(t *testing.T) {
	p, by := loadActPromise(t)
	for _, want := range []struct {
		field, got string
		parts      []string
	}{
		{"free", p.Free, []string{"free", "box"}},
		{"asks", p.Asks, []string{"asks", "checker", "tainted"}},
	} {
		var made []string
		for _, name := range want.parts {
			s, ok := by[name]
			if !ok {
				t.Fatalf("no %q sentence", name)
			}
			made = append(made, s.said())
		}
		if joined := strings.Join(made, " "); want.got != joined {
			t.Errorf("%s says %q, but its sentences make %q: a clause in the words has no calls, or the reverse", want.field, want.got, joined)
		}
	}
	for _, s := range p.Sentences {
		if s.Text != "" && s.ProvedBy == "" {
			t.Errorf("the %q sentence is fixed text with nothing that proves it", s.Name)
		}
	}
}

func TestEveryClauseOfTheActSentencesIsWhatTheShippedPolicyDecides(t *testing.T) {
	freshTaintScope(t)
	t.Setenv("OPENASSIST_WORKSPACE", "")
	p := workspacePolicy(t)
	promise, _ := loadActPromise(t)
	byWords := map[string]actClause{}
	for _, s := range promise.Sentences {
		for _, c := range s.Clauses {
			if len(c.SameAs) == 0 {
				byWords[c.Words] = c
			}
		}
	}
	n := 0
	// run puts each of `calls` through Authorize and holds its answer to `want`; `words` is the clause the answer is reported under.
	run := func(words, want string, afterWebRead bool, calls []actCall) {
		for _, call := range calls {
			n++
			trace := "t-act-" + string(rune('a'+n%26)) + string(rune('a'+n/26%26)) + string(rune('a'+n/676))
			if afterWebRead {
				read := ToolCall{TraceID: trace, SpanID: "read", Ns: "work", Tool: "web_fetch",
					ToolInput: map[string]any{"url": "https://pypi.org/simple/"}}
				if !p.RecordRead(read, p.Authorize(read)) || !TraceTainted(trace) {
					t.Fatalf("%q: control: the web read did not mark the turn", words)
				}
			}
			tc := ToolCall{TraceID: trace, SpanID: "s", Ns: "work", Tool: call.Tool, Cwd: "/workspace", ToolInput: call.Input}
			if call.Command != "" {
				tc = shellCall("/workspace", trace, "s", call.Command)
			}
			got := p.Authorize(tc)
			switch want {
			case "allow":
				if got.Decision != DecisionAllow {
					t.Errorf("%q: %s %v%s answered %s/%s, but the words say it runs without asking", words, call.Tool, call.Input, call.Command, got.Decision, got.Rule)
				}
			case "ask":
				if got.Decision != DecisionNeedApproval {
					t.Errorf("%q: %s %v%s answered %s/%s, but the words say it asks", words, call.Tool, call.Input, call.Command, got.Decision, got.Rule)
				}
			default:
				t.Errorf("%q: want is %q, not allow or ask", words, want)
			}
		}
	}
	for _, s := range promise.Sentences {
		for _, c := range s.Clauses {
			if len(c.SameAs) > 0 {
				// A clause said again in other words (the composer's foot) claims its own `want`, and the calls of every clause it names
				// are run against that `want`: naming a clause that decides otherwise fails here, not just naming one that is missing.
				var names []string
				var one string
				if json.Unmarshal(c.SameAs, &one) == nil {
					names = []string{one}
				} else if err := json.Unmarshal(c.SameAs, &names); err != nil {
					t.Fatalf("%q: same_as is neither a clause nor a list of them", c.Words)
				}
				for _, name := range names {
					target, ok := byWords[name]
					switch {
					case !ok:
						t.Errorf("%q is proved by %q, which is no clause with calls", c.Words, name)
					case target.Want != c.Want:
						t.Errorf("%q says %q but is proved by %q, which says %q", c.Words, c.Want, name, target.Want)
					case len(target.Calls) == 0 && target.ProvedBy == "":
						t.Errorf("%q is proved by %q, which has no calls and names no file that proves it", c.Words, name)
					default:
						run(c.Words, c.Want, target.AfterWebRead, target.Calls)
					}
				}
				continue
			}
			if c.ProvedBy != "" {
				continue // held by the file it names, which reads this fixture back (tests/plugins/test_act_promise.py)
			}
			if len(c.Calls) < 10 {
				t.Errorf("%q has %d calls; every clause is held to at least ten spellings", c.Words, len(c.Calls))
			}
			run(c.Words, c.Want, c.AfterWebRead, c.Calls)
		}
	}
}
