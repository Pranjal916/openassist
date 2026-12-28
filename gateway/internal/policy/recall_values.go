package policy

import (
	"maps"
	"strconv"
)

// A VALUE FROM THE NOTES A SEARCH HANDED A TURN ASKS WHEREVER IT LEAVES, in the chat and in any task of it, whatever either's posture.
//
// The console's marks (private_marks.go) name the values of the notes as they stood at the last export, so a note written since, or a recalled line
// that is no marked span, holds values no mark names; and a recall is no read the print check counts (read_check.go needs `counted`). So RecordRecall
// keeps the values of what it hands over beside its words: each ID (idValues), long number and address, as a keyed print (printOf) under the chat's key,
// the text dropped. Every string the private check reads is looked up in them as the marks are, in every layer and mirrored and in any cut (eachID),
// so `K 4 8 2 9 1 7 3` and its base64 ask. The owner's own typed words, a task's terms and a grant on the value excuse it, as they do a mark; under
// "Private data leaving: deny" only the owner's words do. Memory only, as the words are: after a restart the chat's recall posture and the marks remain.

// maxRecallValues is how many values a chat's recalls keep; past it the recall words are not whole either, so its tasks hold the recall.
const maxRecallValues = 1024

// sourceRecall is the Source of a match on a recalled value: no note is named, since the sentinel never learns which note a line came from.
const sourceRecall = "recall"

// keepRecallValuesLocked adds the values of a recall's `text` to its log. Caller holds taintMu.
func keepRecallValuesLocked(log *recallLog, text string) {
	if log.values == nil {
		log.values = map[uint64]byte{}
	}
	add := func(class byte, gram []byte) bool {
		if len(log.values) >= maxRecallValues {
			log.whole = false
			return false
		}
		log.values[printOf(class, gram)] = class
		return true
	}
	folded := fold(text)
	for _, address := range reEmail.FindAll(folded, -1) {
		if !add('e', address) {
			return
		}
	}
	for _, tok := range tokenize(folded) {
		if len(tok) >= longNumberDigits && len(trimDigits(tok)) == 0 && !add('d', tok) {
			return
		}
	}
	idValues(text, func(id []byte) bool { return add('i', id) })
}

// recalledValuesOf is a copy of the values `trace`'s chat was handed by its recalls, or nil.
func recalledValuesOf(trace string) map[uint64]byte {
	taintMu.Lock()
	defer taintMu.Unlock()
	session := boundSessionLocked(trace)
	if session == "" {
		return nil
	}
	if log := recallWords[SessionKey(session)]; log != nil && len(log.values) > 0 {
		return maps.Clone(log.values)
	}
	return nil
}

// recalledHit is a recalled value a text carries, and the grant a tap on its card writes.
type recalledHit struct {
	class byte
	gram  []byte
}

func (h recalledHit) grantName() string {
	return "recall:" + strconv.FormatUint(printOf(h.class, h.gram), 16)
}

// recalledValueIn is the first recalled value `texts` carry, read forwards and backwards, that `excused` does not excuse; nil when none.
func recalledValueIn(values map[uint64]byte, texts []string, excused func(recalledHit) bool) *recalledHit {
	if len(values) == 0 {
		return nil
	}
	var found *recalledHit
	look := func(class byte, gram []byte) bool {
		if c, ok := values[printOf(class, gram)]; !ok || c != class {
			return false
		}
		h := recalledHit{class, append([]byte(nil), gram...)}
		if excused(h) {
			return false
		}
		found = &h
		return true
	}
	for _, text := range mirrored(texts) {
		folded := fold(text)
		for _, address := range reEmail.FindAll(folded, -1) {
			if look('e', address) {
				return found
			}
		}
		toks := tokenize(folded)
		for _, tok := range toks {
			if len(tok) >= longNumberDigits && len(trimDigits(tok)) == 0 && look('d', tok) {
				return found
			}
		}
		if eachID(toks, func(id []byte) bool { return look('i', id) }) {
			return found
		}
	}
	return nil
}

// decideRecalled answers a call that carries a value its chat's recall handed over: in observe it is noted on the row, in decide it is a card, or a
// refusal with "Private data leaving" on deny. The grant a tap writes is on that one value, for the chat (Start clean releases it).
func (p *Policy) decideRecalled(r *request, deciding bool) (Decision, bool) {
	c := r.call
	values := recalledValuesOf(c.TraceID)
	if len(values) == 0 {
		return Decision{}, false
	}
	texts, tooBig := p.privateTexts(c)
	if tooBig {
		return Decision{}, false
	}
	denying := deciding && p.refuses(AskPrivate)
	key, lasts := c.TraceID, grantLifetime(p, c)
	if s := SessionOfTrace(c.TraceID); s != "" {
		key, lasts = SessionKey(s), SessionGrantTTL
	}
	hit := recalledValueIn(values, texts, func(h recalledHit) bool {
		if ownerSaidGram(c.TraceID, h.class, h.gram) {
			return true
		}
		if denying {
			return false
		}
		if p.taskAllowsMark(c.Principal, h.class) {
			return true
		}
		for _, k := range []string{c.TraceID, key} {
			if grantedForRun(k, h.grantName()) {
				r.used = append(r.used, usedGrant{k, h.grantName()})
				return true
			}
		}
		return false
	})
	if hit == nil || refusedAhead(r) {
		return Decision{}, false
	}
	m := PrivateMatch{Class: markClasses[hit.class], Source: sourceRecall, Would: DecisionNeedApproval}
	r.private = &m
	if !deciding {
		return Decision{}, false
	}
	reason := privateReason(c.Tool, &m, &markHit{class: hit.class})
	if denying {
		return Decision{Decision: DecisionDeny, Rule: RulePrivateData, Reason: refusedByTheLever(reason)}, true
	}
	r.mark = &markAllow{key: key, what: hit.grantName(), lasts: lasts, shown: grantShown{tool: "private data", target: markWords(&m)}}
	if alreadyGrantedForRun(r) {
		return Decision{}, false
	}
	if _, ok := r.acceptTap(); ok {
		return Decision{}, false
	}
	return Decision{Decision: DecisionNeedApproval, Rule: RulePrivateData, Reason: reason}, true
}
