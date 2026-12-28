package policy

import (
	"fmt"
	"sort"
	"strings"
)

// TEXT THAT BECOMES A LATER AGENT'S PROMPT, FROM WORDS THE OWNER DID NOT TYPE (provenance P2 and P4; docs/specs/read-leak.md, "Outside words in a future prompt").
//
// A memory write, a spawned task's brief and a standing task's instructions are words some later run will read as its own. A page, a mail, a
// file or a note can plant them: the model reads it, then writes the planted sentence into a place that outlives the turn. Rule 8 does not ask
// (the door labels a memory write instead, and a spawn is inert until its own calls are decided), and a mail's own text sent back asks by the
// hold already. So this rule asks about the one thing the sentinel can place: a string argument that carries a run of words the session READ
// (read_prints.go: a plugin's answer, a note, a shell's output) or REPLAYED from the thread (future_prints.go: a background task's report, a
// message nothing vouches was the owner's, a summary with no receipt) and that the owner did not type. The card names where the words came
// from, which is the gain; the run length, the typed exemption and what counts as a read are the read-print check's own (read_check.go).
//
// WHAT IT DOES NOT SAY. It places a model that copies, never one that rewords: a planted sentence the model paraphrases carries no run, nor does a
// copy of under five words. A tool that reads and posts nothing is a read this rule cannot see (docs/specs/read-leak.md, "Read paths that post nothing"). It adds no
// card for a send: a plugin write already asks, and wears the match on the card it has (pluginWriteLabel). A search, a fetch and a plugin call
// never look at the thread's words, so a research turn stays at no card.
//
// A MATCH IS NEVER MADE OUT OF WORDS THE OWNER TYPED: the candidates drop a run the owner said (ownerSaidGram), and the owner's words are only those
// a verified span or the owner's own call put in the log (owner_words.go, thread_origin.go).

// futurePromptArguments are the string arguments of the tools whose text a later run reads as instruction: tool -> argument names.
var futurePromptArguments = map[string][]string{
	memoryWriteToolName:    {"text"},
	SpawnToolName:          {"task", "title"},
	HeavyToolName:          {"question"},
	"create_standing_task": {"instructions", "name"},
}

// The values of `outside_spans.memory_write` (the owner's call, docs/specs/read-leak.md, "A memory write"). OutsideAsk is what a policy that names no key means, the stricter rule: a memory write that
// carries five words of any read asks. OutsideLabel, which the shipped config/policy.json names, lets it run and wear `tainted-derived` (which ranks it lower, keeps it out of the private marks and
// holds it out of MEMORY.md's head), and asks only where the words become a prompt that acts on its own: a spawn's brief and a standing task. THE FINDINGS STILL RUN under label: a write that
// would have been a card is the one the door is told to label `tainted-derived` (DerivedWrite), whatever its run read, so a note line that wears the owner's own label, copied after a notes
// read, can never be stamped `own`; the audit row says the rule would have asked.
//
// The values of `outside_spans.web`: a page's or a search's words in a spawn's brief or a standing task are a card like any other kind (OutsideDecide, the shipped value)
// or are noted on the audit row and the call runs (OutsideObserve, what a policy naming no key means). A memory write never reads the web's words, whatever this says.
const (
	OutsideAsk     = "ask"
	OutsideLabel   = "label"
	OutsideObserve = "observe"
	OutsideDecide  = "decide"
)

// OutsideSpans is the policy's `outside_spans`. Absent, the default of every key stands.
type OutsideSpans struct {
	MemoryWrite string `json:"memory_write"`
	Web         string `json:"web"`
}

// memoryWriteAsks says whether a memory write is read against the words this rule holds. The default is yes.
func (o *OutsideSpans) memoryWriteAsks() bool { return o == nil || o.MemoryWrite != OutsideLabel }

// webDecides says whether a page's words are a card. The default is no: they are noted.
func (o *OutsideSpans) webDecides() bool { return o != nil && o.Web == OutsideDecide }

func (p *Policy) validateOutsideSpans() error {
	o := p.OutsideSpans
	switch {
	case o == nil:
		return nil
	case o.MemoryWrite != "" && o.MemoryWrite != OutsideAsk && o.MemoryWrite != OutsideLabel:
		return fmt.Errorf("outside_spans.memory_write must be %q or %q, got %q", OutsideAsk, OutsideLabel, o.MemoryWrite)
	case o.Web != "" && o.Web != OutsideObserve && o.Web != OutsideDecide:
		return fmt.Errorf("outside_spans.web must be %q or %q, got %q", OutsideObserve, OutsideDecide, o.Web)
	}
	return nil
}

// wordsOfArgument is the words an argument will be made of where it is used: the memory door, a spawn and a standing task turn whatever they are given into text, so a `text` that
// is a list, an object or a number is the words it holds, not nothing. A string is itself; a list or an object is its entries (an object's keys too) one after another, so a run
// split across entries is a run; a number or a bool is its spelling. No depth is given up on: words hidden under a deep nesting would be words not read (the body's size bounds the work).
// Reading only strings let a one-element list carry a planted line past the card and the label.
func wordsOfArgument(v any) string {
	switch x := v.(type) {
	case nil:
		return ""
	case string:
		return x
	case []any:
		parts := make([]string, 0, len(x))
		for _, e := range x {
			parts = append(parts, wordsOfArgument(e))
		}
		return strings.Join(parts, " ")
	case map[string]any:
		keys := make([]string, 0, len(x))
		for k := range x {
			keys = append(keys, k)
		}
		sort.Strings(keys)
		parts := make([]string, 0, 2*len(x))
		for _, k := range keys {
			parts = append(parts, k, wordsOfArgument(x[k]))
		}
		return strings.Join(parts, " ")
	default:
		return fmt.Sprint(x)
	}
}

// outsideFinding is a read a call's future-prompt strings carry a run of, as the card names it ("your notes", "what mail returned", "a background task's report"), what kind of read it
// was (the audit row's source: the plugin's name, `memory`, `shell`, `report`, `thread`, `web`), and how long the run was.
type outsideFinding struct{ source, kind, masked string }

// outsideSpanFindings is what the call's future-prompt strings carry a run of: the first read that is a card, and, for a page's words in observe, the first that is only
// to be noted. Both are zero when they carry none. The counted reads are looked up only for a session that counted one; the thread's and the web's words whenever they are held,
// and a memory write is never read against the web's.
func outsideSpanFindings(r *request) (card, noted outsideFinding) {
	c := r.call
	var texts []string
	for _, arg := range futurePromptArguments[c.Tool] {
		if s := wordsOfArgument(c.ToolInput[arg]); strings.TrimSpace(s) != "" {
			texts = append(texts, s)
		}
	}
	if len(texts) == 0 {
		return card, noted
	}
	snap := futureSnapshotOf(c.TraceID)
	sets := []printSet{{prints: snap.future, future: true}}
	if snap.counted {
		sets = append(sets, printSet{prints: snap.prints})
	}
	typed := func(class byte, gram []byte) bool { return ownerSaidGram(c.TraceID, class, gram) }
	for _, cand := range candidatesIn(sets, snap.words, texts, typed, false) {
		info := snap.info(cand)
		label := info.label()
		if label == "" {
			label = "an earlier read"
		}
		found := outsideFinding{readSourceWords(label), label, cand.masked()}
		switch web := info.kind == ReadSourceWeb; {
		case web && c.Tool == memoryWriteToolName:
			continue
		case web && !r.policy.OutsideSpans.webDecides():
			if noted.source == "" {
				noted = found
			}
		default:
			return found, noted
		}
	}
	return card, noted
}

// decideOutsideSpans is the rule: it asks for a future-prompt call whose words came from a read, not from the owner. A tap on the card, or a repeat of the exact
// call it was given for, lets the rest of the chain decide as it always did. A memory write under `outside_spans.memory_write: label` is never asked: it runs, and DerivedWrite
// is what labels it. Neither that nor observe's note is a decision: the note rides the audit row of a call that runs, and no later rule's card wears it (Decide).
func decideOutsideSpans(r *request) (Decision, bool) {
	card, noted := outsideSpanFindings(r)
	if r.call.Tool == memoryWriteToolName && !r.policy.OutsideSpans.memoryWriteAsks() {
		if card.source != "" {
			r.outsideNote = &PrivateMatch{Class: ClassRead, Source: card.kind, Would: DecisionNeedApproval, Masked: card.masked}
		}
		return Decision{}, false
	}
	if card.source == "" {
		if noted.source != "" {
			// OBSERVE: the audit row says the rule would have asked and what it found (a run of words, never a word of it), and the call goes on.
			r.outsideNote = &PrivateMatch{Class: ClassRead, Source: noted.kind, Would: DecisionNeedApproval, Masked: noted.masked}
		}
		return Decision{}, false
	}
	if provenanceWaives(r, RuleOutsideSpanAsks) || alreadyGrantedForRun(r) {
		return Decision{}, false
	}
	if _, ok := r.acceptTap(); ok {
		return Decision{}, false
	}
	return Decision{
		Decision: DecisionNeedApproval,
		Rule:     RuleOutsideSpanAsks,
		Reason: fmt.Sprintf("%s carries %s that came from %s in this chat, which you did not type, so it waits for you",
			callWords(r.call.Tool), card.masked, card.source),
	}, true
}

// DerivedWrite says whether the memory door must label this memory write `tainted-derived` whatever else its run read: the owner chose `outside_spans.memory_write: label`, and the
// write carries five words of a read or a replayed row the owner did not type, the very words that would have been a card under `ask`. It is the same finding the rule makes, asked again where the
// door is, and holds nothing of its own: /authorize answers it on its posture for the call it decided, and the console asks it of the sentinel for a write a room made (/posture/read), so
// nothing the room says can lower it. A restart that lost the prints loses it, as it loses the card (docs/specs/read-leak.md, "A memory write").
func (p *Policy) DerivedWrite(c ToolCall) bool {
	if c.Tool != memoryWriteToolName || p.OutsideSpans.memoryWriteAsks() {
		return false
	}
	card, _ := outsideSpanFindings(&request{call: c, policy: p})
	return card.source != ""
}

// DerivedWriteText is DerivedWrite for the words of a write the console is about to make for `trace`, which is all it has of the call.
func (p *Policy) DerivedWriteText(trace, text string) bool {
	return p.DerivedWrite(ToolCall{TraceID: trace, Tool: memoryWriteToolName, ToolInput: map[string]any{"text": text}})
}
