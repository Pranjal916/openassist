package policy

import (
	"errors"
	"fmt"
	"slices"
	"sort"
	"strconv"
	"strings"

	"openassist/gateway/internal/effects"
)

// ReadCheck is the policy's `read_check`: the run length (how many words in a row make a print) and the mode, observe or decide. It is its own
// mode beside private_check's, so the marks can decide while this one is still being measured (docs/specs/read-leak.md, "What it does").
type ReadCheck struct {
	Words int    `json:"words"`
	Mode  string `json:"mode"`
}

const (
	// A run shorter than 4 words cards ordinary phrases and a longer one lets a sentence through in pieces; the shipped run is 5.
	MinReadWords = 4
	MaxReadWords = 12
)

// ReadWords is the run length the read check hashes at, or 0 where the policy has no read check and so keeps no prints.
func (p *Policy) ReadWords() int {
	if p.ReadCheck == nil {
		return 0
	}
	return p.runWords()
}

// runWords is the run length a session's reads are hashed and looked up at: the policy's, or the fixed default while there is no check.
func (p *Policy) runWords() int {
	if p.ReadCheck != nil && p.ReadCheck.Words > 0 {
		return p.ReadCheck.Words
	}
	return ReadWordsDefault
}

// validateRead: the check names a run length inside the bounds and a mode, and it needs the private-data check, whose arguments it reads.
func (p *Policy) validateRead() error {
	c := p.ReadCheck
	switch {
	case c == nil:
		return nil
	case p.PrivateCheck == nil:
		return errors.New("read_check reads the arguments private_arguments names, so it needs private_check")
	case c.Words < MinReadWords || c.Words > MaxReadWords:
		return fmt.Errorf("read_check.words must be from %d to %d, got %d", MinReadWords, MaxReadWords, c.Words)
	case c.Mode != PrivateObserve && c.Mode != PrivateDecide:
		return fmt.Errorf("read_check.mode must be %q or %q, got %q", PrivateObserve, PrivateDecide, c.Mode)
	}
	return nil
}

// THE CHECK ON WHAT A SESSION READ (docs/specs/read-leak.md, "The decision" and "Gaps").
//
// A search or a URL that goes out is read against the prints of what the session read (read_prints.go): a run of `words` words in a row that
// a plugin, the notes or a shell returned is a private-data card, class `read`, and a session that can no longer vouch for what it
// read (a gap) cards what is not the owner's words, class `unchecked`. It stands after credentials, ID shapes and marks, ahead of the
// outbound-string and egress rules, so the sharper finding names the card. THE REPORT IS THE AGENT'S OWN: this catches a model pasting what it
// read and nothing that means to leak, and no card says that nothing left.
//
// The mode is the check's own (read_check.mode). In observe a finding is noted on the row as `private_match` and the call goes on; in decide it
// is a card, a refusal when "Private data leaving" is on Deny, and a refusal when nobody can be asked (withNobodyToAsk; docs/specs/park-resume.md, "What can park").
const (
	// ClassRead is a private_match whose Source is the plugin or kind of read the run of words came from, and Masked how long the run was.
	ClassRead = "read"
	// ClassUnchecked is a private_match for a session in gap: nothing in the call matched, but the check cannot say that nothing in it was read.
	ClassUnchecked = "unchecked"
	// sourceSession is the Source of an unchecked match: it names no read, because it is about all of them.
	sourceSession = "session"
)

func isReadClass(m *PrivateMatch) bool { return m.Class == ClassRead || m.Class == ClassUnchecked }

// readSinkTool says which tools' arguments are read against what the session read.
func readSinkTool(tool string) bool {
	switch tool {
	case SearchToolName, cloudSearchToolName, localFetchToolName, cloudFetchToolName:
		return true
	}
	return false
}

// readSink says what a call is read against the session's reads, and as which kind of sink. The web tools are the first (their private arguments, and a
// gap cards them too). A READ-CLASS PLUGIN TOOL ON A ROOM THAT REACHES A HOST is the second (docs/specs/read-leak.md, "What counts as a read, and what is checked"): E2 asks about text one plugin returned only when
// it goes to another plugin, and misses a note carried to a plugin's own read; the room's own traffic cannot be seen, so its arguments are the last
// place to look. It skips that plugin's own prints (its text feeding its own next call), and it is never a write: a write already asks.
func (p *Policy) readSink(r *request) (strs []string, ownPlugin string, web, ok bool) {
	c := r.call
	if readSinkTool(c.Tool) {
		return p.privateStrings(c), "", true, true
	}
	if r.plugin != nil && r.plugin.exfil && p.Declared[c.Tool].Direction == effects.DirectionRead {
		return p.askedPluginStrings(c), pluginOf(c.Tool), false, true
	}
	return nil, "", false, false
}

// withoutOwn drops the findings that are the called plugin's own text: a plugin's answer feeding its own next call is not a note carried out of it.
func (s readSnapshot) withoutOwn(cands []readCandidate, plugin string) []readCandidate {
	if plugin == "" {
		return cands
	}
	return slices.DeleteFunc(cands, func(c readCandidate) bool {
		info, known := s.reads[c.ordinal]
		return known && info.kind == ReadSourcePlugin && info.plugin == plugin
	})
}

// readGrantName is the grant a tap on a read's card writes: that read and the host the card named, nothing wider. It lives under the trace the tap was
// given on, for the run's lifetime, so the chat's next turn asks again.
func readGrantName(ordinal uint16, host string) string {
	return "read:" + strconv.Itoa(int(ordinal)) + "@" + strings.ToLower(host)
}

// readCandidate is a run of the session's read that a call carries. `future` says the ordinal is a future-only read's (future_prints.go), which only a future prompt looks up.
type readCandidate struct {
	ordinal uint16
	class   byte // 'r' a run of words, 'd' a long number, 'e' an address, 'i' an ID (a value of letters and digits, idValues)
	words   int  // for a run, its length in words
	future  bool
}

func (c readCandidate) masked() string {
	switch c.class {
	case 'd':
		return "a long number"
	case 'e':
		return "an email address"
	case 'i':
		return "an ID"
	}
	return strconv.Itoa(c.words) + " words in a row"
}

// AN ID OR A LONG NUMBER FROM A PRIVATE READ ASKS WHEREVER IT GOES, under the private check's own mode and whatever read_check's is: it is a value of
// the owner's, as sharp as a mark (private_marks.go), where a run of words is still being measured. A private read is the notes and a plugin given a
// secret or a folder of the owner's (holdsPrivate); a shell runs in the agent's own folder, and a plugin with neither returns what anyone can read.
func (p *Policy) valueDecides(snap readSnapshot, cand readCandidate) bool {
	if p.PrivateCheck == nil || p.PrivateCheck.Mode != PrivateDecide || (cand.class != 'i' && cand.class != 'd') {
		return false
	}
	switch info := snap.reads[cand.ordinal]; info.kind {
	case ReadSourceMemory:
		return true
	case ReadSourcePlugin:
		return p.plugins.holdsPrivate(info.plugin)
	}
	return false
}

// printSet is one sorted list of prints a call is looked up in: the counted reads', or the future-only ones'.
type printSet struct {
	prints []uint64
	future bool
}

// readCandidates is every counted read the texts carry a run of, forwards or backwards (mirrored): what a search, a fetch and a plugin call are read
// against. It never sees a future-only read.
func readCandidates(snap readSnapshot, texts []string, typed func(class byte, gram []byte) bool) []readCandidate {
	return candidatesIn([]printSet{{prints: snap.prints}}, snap.words, mirrored(texts), typed, true)
}

// candidatesIn is every read of `sets` the texts carry a run of, longest first: for each ordinal the longest run of consecutive words whose prints are that read's,
// and any long number or address that is, and with `ids` any ID (a counted read's value, however the call spells it: eachID). A run the owner typed is not a
// finding (the owner's own words), and breaks the run it was in.
func candidatesIn(sets []printSet, wordsIn int, texts []string, typed func(class byte, gram []byte) bool, ids bool) []readCandidate {
	type source struct {
		ordinal uint16
		future  bool
	}
	best := map[readCandidate]readCandidate{} // keyed by (ordinal, class, future)
	keep := func(c readCandidate) {
		key := readCandidate{ordinal: c.ordinal, class: c.class, future: c.future}
		if was, ok := best[key]; !ok || c.words > was.words {
			best[key] = c
		}
	}
	found := func(class byte, gram []byte) []source {
		var out []source
		hash := printOf(class, gram)
		for _, set := range sets {
			for _, o := range ordinalsOf(set.prints, hash) {
				out = append(out, source{o, set.future})
			}
		}
		if len(out) > 0 && typed(class, gram) {
			return nil
		}
		return out
	}
	held := false
	for _, set := range sets {
		held = held || len(set.prints) > 0
	}
	if !held {
		return nil
	}
	for _, text := range texts {
		folded := fold(text)
		for _, address := range reEmail.FindAll(folded, -1) {
			for _, o := range found('e', address) {
				keep(readCandidate{ordinal: o.ordinal, class: 'e', words: 1, future: o.future})
			}
		}
		toks := tokenize(folded)
		for _, tok := range toks {
			if len(tok) >= longNumberDigits && len(trimDigits(tok)) == 0 {
				for _, o := range found('d', tok) {
					keep(readCandidate{ordinal: o.ordinal, class: 'd', words: 1, future: o.future})
				}
			}
		}
		if ids {
			eachID(toks, func(id []byte) bool {
				for _, o := range found('i', id) {
					keep(readCandidate{ordinal: o.ordinal, class: 'i', words: 1, future: o.future})
				}
				return false
			})
		}
		run := map[source]int{}
		for i := 0; i+wordsIn <= len(toks); i++ {
			next := map[source]int{}
			for _, o := range found('r', joinTokens(toks[i:i+wordsIn])) {
				next[o] = run[o] + 1
				keep(readCandidate{ordinal: o.ordinal, class: 'r', words: next[o] + wordsIn - 1, future: o.future})
			}
			run = next
		}
	}
	out := make([]readCandidate, 0, len(best))
	for _, c := range best {
		out = append(out, c)
	}
	sort.Slice(out, func(i, j int) bool {
		if out[i].words != out[j].words {
			return out[i].words > out[j].words
		}
		if out[i].future != out[j].future {
			return !out[i].future
		}
		if out[i].ordinal != out[j].ordinal {
			return out[i].ordinal < out[j].ordinal
		}
		return out[i].class < out[j].class
	})
	return out
}

// readCoveredWords notes on the request every word of `texts` that sits in a run, a long number or an address of a read the owner granted to this host:
// what the grant answers for, word by word, when a private chat's search is held to the owner's words (privateSearchWord). An ID is left out, so a
// word only an ID would cover still asks; the texts are read as written, not mirrored.
func readCoveredWords(r *request, snap readSnapshot, texts []string, granted map[uint16]bool) {
	if len(granted) == 0 {
		return
	}
	of := func(class byte, gram []byte) bool {
		for _, o := range ordinalsOf(snap.prints, printOf(class, gram)) {
			if granted[o] {
				return true
			}
		}
		return false
	}
	for _, text := range texts {
		folded := fold(text)
		for _, address := range reEmail.FindAll(folded, -1) {
			if of('e', address) {
				r.coverWords(string(address))
			}
		}
		toks := tokenize(folded)
		for _, tok := range toks {
			if len(tok) >= longNumberDigits && len(trimDigits(tok)) == 0 && of('d', tok) {
				r.coverWords(string(tok))
			}
		}
		for i := 0; snap.words > 0 && i+snap.words <= len(toks); i++ {
			if gram := joinTokens(toks[i : i+snap.words]); of('r', gram) {
				r.coverWords(string(gram))
			}
		}
	}
}

// readSourceWords is a read's source as the card names it: a plugin by its name, the others by what they are.
func readSourceWords(label string) string {
	switch label {
	case ReadSourceMemory:
		return "your notes"
	case ReadSourceShell:
		return "a shell command"
	case ReadSourceReport:
		return "a background task's report"
	case ReadSourceThread:
		return "a message not verified as yours"
	case ReadSourceWeb:
		return "a web page"
	}
	return "what " + label + " returned"
}

// readWords is the match in the owner's words: "8 words in a row from what filesystem returned in this chat". It holds the length of the run and the
// name of the read, never a letter of the run.
func readWords(m *PrivateMatch) string {
	if m.Class == ClassUnchecked {
		return "text this chat can no longer check"
	}
	return m.Masked + " from " + readSourceWords(m.Source) + " in this chat"
}

// readReason is the card's sentence for a read match or a gap.
func readReason(what string, m *PrivateMatch) string {
	if m.Class == ClassUnchecked {
		return what + " carries text this chat can no longer check against everything it read, so it waits for you; Start clean clears it"
	}
	return what + " carries " + readWords(m) + ", so it waits for you"
}

// decideRead is the last of the private-data check's three questions: after a credential, an ID shape and a mark, does this call carry a run of
// words the session read, and if it cannot be told, is the session in gap. Observe notes the finding on the request and passes; decide answers it.
func (p *Policy) decideRead(r *request) (Decision, bool) {
	rc, c := p.ReadCheck, r.call
	if rc == nil {
		return Decision{}, false
	}
	strs, own, web, sink := p.readSink(r)
	if !sink {
		return Decision{}, false
	}
	snap := readSnapshotOf(c.TraceID)
	if !snap.counted {
		return Decision{}, false // the session read nothing this check counts: a research turn is at no card
	}
	deciding, denying := rc.Mode == PrivateDecide, p.refuses(AskPrivate)
	host, _ := subject(r.effects)
	typed := func(class byte, gram []byte) bool { return ownerSaidGram(c.TraceID, class, gram) }

	// 1. A PRINT STILL HELD CARDS, in a gap too. A read the owner already allowed to this host in this run does not; with the lever on Deny no earlier
	// grant counts, as for a mark. A finding that decides (an ID or a long number from a private read: valueDecides) names the card ahead of a longer run
	// that would only be noted.
	texts, _ := textsOf(strs)
	var open *readCandidate
	openDecides := false
	var granted []usedGrant
	grantedReads := map[uint16]bool{}
	for _, cand := range snap.withoutOwn(readCandidates(snap, texts, typed), own) {
		name := readGrantName(cand.ordinal, host)
		if !denying && grantedForRun(c.TraceID, name) {
			granted = append(granted, usedGrant{c.TraceID, name})
			grantedReads[cand.ordinal] = true
			continue
		}
		if decides := deciding || p.valueDecides(snap, cand); open == nil || (decides && !openDecides) {
			open, openDecides = &cand, decides
		}
	}
	if open != nil {
		if refusedAhead(r) {
			return Decision{}, false
		}
		m := PrivateMatch{Class: ClassRead, Source: snap.reads[open.ordinal].label(), Would: DecisionNeedApproval, Masked: open.masked()}
		if m.Source == "" {
			m.Source = "an earlier read"
		}
		r.private = &m
		if !openDecides {
			return Decision{}, false
		}
		reason := readReason(callWords(c.Tool), &m)
		if denying {
			return Decision{Decision: DecisionDeny, Rule: RulePrivateData, Reason: refusedByTheLever(reason)}, true
		}
		r.mark = &markAllow{key: c.TraceID, what: readGrantName(open.ordinal, host), lasts: grantLifetime(p, c),
			shown: grantShown{tool: "private data", target: markWords(&m) + " · " + r.plugin.destinations(host)}}
		if alreadyGrantedForRun(r) {
			return Decision{}, false
		}
		if _, ok := r.acceptTap(); ok {
			return Decision{}, false
		}
		return Decision{Decision: DecisionNeedApproval, Rule: RulePrivateData, Reason: reason}, true
	}
	r.used = append(r.used, granted...)
	readCoveredWords(r, snap, texts, grantedReads)

	// 2. A GAP CARDS WHAT IS NOT THE OWNER'S WORDS. The session counted a read it can no longer vouch for the whole of (a restart, an eviction, a
	// read nobody posted), so a string it cannot place is held to what the owner typed, as the marks' fail-strict path holds it (rt-48).
	// The gap is about the checked arguments of the web tools; a plugin's read keeps the rules it had beside the prints it still holds.
	if !snap.gap || !web {
		return Decision{}, false
	}
	foreign := false
	for _, s := range strs {
		if !ownerSaid(c.TraceID, s) {
			foreign = true
			break
		}
	}
	if !foreign || refusedAhead(r) {
		return Decision{}, false
	}
	m := PrivateMatch{Class: ClassUnchecked, Source: sourceSession, Would: DecisionNeedApproval}
	r.private = &m
	if !deciding {
		return Decision{}, false
	}
	reason := readReason(callWords(c.Tool), &m)
	if denying {
		return Decision{Decision: DecisionDeny, Rule: RulePrivateData, Reason: refusedByTheLever(reason)}, true
	}
	// A tap on a gap card is Allow once: acceptTap writes no grant for it, and no earlier grant stands in for it.
	r.gapCard = true
	if _, ok := r.acceptTap(); ok {
		return Decision{}, false
	}
	return Decision{Decision: DecisionNeedApproval, Rule: RulePrivateData, Reason: reason}, true
}

// labelledRules are the pauses a plugin write already raises on its own account: E2's card for a string another plugin's answer chose, doctrine rule 8's
// for a turn that read something untrusted, and the hold. A print match does not add a pause beside them and does not change which one asks; it rides on
// whichever does, so the card wears From, To and What leaves. Overnight such a write still parks (only a RulePrivateData pause never parks: docs/specs/park-resume.md, "What can park").
var labelledRules = map[string]bool{RuleOutboundStringAsks: true, RuleRecipientFromOutsideAsks: true, RuleTaintedTurnAsks: true, RuleNeedsApproval: true}

// fetchLabelledRules are a fetch's own pauses (an address nothing issued, a host off the list at `read: ask`): when the read check, observing, noted
// that the URL carries what the session read, the card wears it as a plugin write's does, so a fetch card says private data is leaving when it is.
var fetchLabelledRules = map[string]bool{RuleFetchURLNotIssued: true, RuleEgressAsks: true}

// pluginWriteLabel is the match a plugin write's pause wears: a run of words this session read that the write carries, in what it sends. Nil for a call
// that is not a plugin write, a pause that is not one of labelledRules, and a write that carries nothing the session read; the called plugin's own text
// is left out, as it is for a read. NIL FOR A TASK'S CALL: in a task nothing changes (docs/specs/read-leak.md, "The decision"). A parked card is the park file's words, made again from the file
// at every repair and refile, and the file holds no block; a label would put one in the tag that the repaired card could not carry, and the morning card would
// fall to deny-only after any `sync` or a retry after "Did not run".
func (p *Policy) pluginWriteLabel(r *request, d Decision) *PrivateMatch {
	c := r.call
	if p.ReadCheck == nil || d.Decision != DecisionNeedApproval || !labelledRules[d.Rule] || !isPluginTool(c.Tool) || isTaskCall(c) ||
		p.Declared[c.Tool].Direction == effects.DirectionRead {
		return nil
	}
	snap := readSnapshotOf(c.TraceID)
	if !snap.counted || len(snap.prints) == 0 {
		return nil
	}
	texts, _ := textsOf(p.askedPluginStrings(c))
	typed := func(class byte, gram []byte) bool { return ownerSaidGram(c.TraceID, class, gram) }
	cands := snap.withoutOwn(readCandidates(snap, texts, typed), pluginOf(c.Tool))
	if len(cands) == 0 {
		return nil
	}
	source := snap.reads[cands[0].ordinal].label()
	if source == "" {
		source = "an earlier read"
	}
	return &PrivateMatch{Class: ClassRead, Source: source, Would: DecisionNeedApproval, Masked: cands[0].masked()}
}
