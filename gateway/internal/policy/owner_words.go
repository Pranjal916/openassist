package policy

import (
	"bytes"
	"net/mail"
	"regexp"
	"strings"
	"unicode"
)

// The owner's own words, per chat session: the only text an outbound string may be traced to once
// the session has read the internet (outbound.go). They arrive at /turns/begin from the trusted
// caller and nowhere else, so neither the model nor a page nor a tool result can add to them.
//
// They live in memory and are never written to the ledger: a restart forgets them, and a rule
// that finds no owner words cards every outbound string, which is the strict direction. Both
// bounds below drop or truncate, so an overflow can only add a card, never remove one.
const (
	// MaxOwnerUtterances is how many distinct utterances a session keeps; the oldest goes first.
	MaxOwnerUtterances = 32
	// MaxOwnerUtteranceRunes cuts one utterance after whitespace normalisation; core cuts a
	// message to the same length before it sends it.
	MaxOwnerUtteranceRunes = 4096
	// MaxOwnerSessions is how many sessions keep words at once; the one written longest ago goes
	// first. A released session (Start clean) keeps its words: they are still what the owner said.
	MaxOwnerSessions = 128
)

type ownerLog struct {
	said []string // normalised, oldest first
	at   int64    // unix millis of the last utterance, runGrantClock()
}

// ownerWords is SessionKey -> what the owner typed in that session. Guarded by taintMu, beside
// the session's posture.
var ownerWords = map[string]*ownerLog{}

// normalizeWords collapses every run of whitespace to one space and keeps case: the form an
// utterance is kept in, and the only form an outbound string may already be in.
func normalizeWords(s string) string { return strings.Join(strings.Fields(s), " ") }

// RecordOwnerText keeps what the owner typed this turn under `session`. A repeat moves to the
// newest place. An empty session or text keeps nothing: a trace bound to no session has no owner
// words.
func RecordOwnerText(session, text string) {
	said := normalizeWords(text)
	if r := []rune(said); len(r) > MaxOwnerUtteranceRunes {
		said = string(r[:MaxOwnerUtteranceRunes])
	}
	if session == "" || said == "" {
		return
	}
	key := SessionKey(session)
	taintMu.Lock()
	defer taintMu.Unlock()
	log := ownerWords[key]
	if log == nil {
		if len(ownerWords) >= MaxOwnerSessions {
			dropOldestOwnerLogLocked()
		}
		log = &ownerLog{}
		ownerWords[key] = log
	}
	log.at = runGrantClock().UnixMilli()
	kept := log.said[:0]
	for _, earlier := range log.said {
		if earlier != said {
			kept = append(kept, earlier)
		}
	}
	kept = append(kept, said)
	if over := len(kept) - MaxOwnerUtterances; over > 0 {
		kept = kept[over:]
	}
	log.said = kept
}

// dropOldestOwnerLogLocked forgets the session whose words were written longest ago. Caller
// holds taintMu.
func dropOldestOwnerLogLocked() {
	oldest, oldestAt := "", int64(0)
	for key, log := range ownerWords {
		if oldest == "" || log.at < oldestAt {
			oldest, oldestAt = key, log.at
		}
	}
	delete(ownerWords, oldest)
}

// ownerSaid reports whether `s` is a verbatim substring, case kept, of one utterance the owner
// typed in `trace`'s session. Only the utterances are normalised: a string that is not already
// (a run of whitespace, a space at either end, any whitespace but one space) is not the owner's
// words, because the number and kind of its gaps would carry a message the owner never typed.
// A trace bound to no session has said nothing.
func ownerSaid(trace, s string) bool {
	if s == "" || s != normalizeWords(s) {
		return false
	}
	taintMu.Lock()
	defer taintMu.Unlock()
	session := boundSessionLocked(trace)
	if session == "" {
		return false
	}
	if log := ownerWords[SessionKey(session)]; log != nil {
		for _, said := range log.said {
			if strings.Contains(said, s) {
				return true
			}
		}
	}
	return false
}

// searchWords is a query's words as a search's owner-words check compares them: case folded, every run of letters or digits one word,
// punctuation and spacing dropped.
func searchWords(s string) []string {
	return strings.FieldsFunc(strings.ToLower(s), func(r rune) bool { return !unicode.IsLetter(r) && !unicode.IsDigit(r) })
}

// ownerWordSet is every word the owner typed in `trace`'s session, as searchWords splits them. A trace bound to no session has said nothing.
func ownerWordSet(trace string) map[string]bool {
	taintMu.Lock()
	defer taintMu.Unlock()
	out := map[string]bool{}
	session := boundSessionLocked(trace)
	if session == "" {
		return out
	}
	if log := ownerWords[SessionKey(session)]; log != nil {
		for _, said := range log.said {
			for _, word := range searchWords(said) {
				out[word] = true
			}
		}
	}
	return out
}

// ownerSaidGram reports whether the tokens of a mark's gram (an address whole) are, in order and unbroken, in one utterance the
// owner typed in `trace`'s session. Marks fold case and drop punctuation, so this compares token sequences, not bytes:
// "sam-lee" is the "Sam LEE" the owner typed and "samlee" is not. An ID (class `i`) is a value, so any spelling of it the owner typed is theirs:
// "zephyr 4471" excuses ZEPHYR-4471. It is the owner's-words exemption for a mark and for nothing else: a shape has none.
func ownerSaidGram(trace string, class byte, gram []byte) bool {
	taintMu.Lock()
	defer taintMu.Unlock()
	session := boundSessionLocked(trace)
	if session == "" || len(gram) == 0 {
		return false
	}
	log := ownerWords[SessionKey(session)]
	if log == nil {
		return false
	}
	want := bytes.Split(gram, []byte{' '})
	for _, said := range log.said {
		folded := fold(said)
		if class == 'e' {
			for _, address := range reEmail.FindAll(folded, -1) {
				if bytes.Equal(address, gram) {
					return true
				}
			}
			continue
		}
		toks := tokenize(folded)
		if class == 'i' {
			if eachID(toks, func(id []byte) bool { return bytes.Equal(id, gram) }) {
				return true
			}
			continue
		}
		for i := 0; i+len(want) <= len(toks); i++ {
			if equalTokens(toks[i:i+len(want)], want) {
				return true
			}
		}
	}
	return false
}

func equalTokens(a, b [][]byte) bool {
	for i := range a {
		if !bytes.Equal(a[i], b[i]) {
			return false
		}
	}
	return true
}

// reTypedAddress is an address in what the owner typed: a local part and a domain, each as long as it runs. The engine finds the leftmost
// match, so a match never starts inside a longer local part (`o'brien@` is one address, never `brien@`).
var reTypedAddress = regexp.MustCompile(`[A-Za-z0-9.!#$%&'*+/=?^_` + "`" + `{|}~-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*`)

// ownerAddresses is the set of addresses the owner typed in `trace`'s session, each lowercased whole (local part and domain), parsed from
// the owner's utterances once per call: the only addresses a send may go to without the recipient rule asking (recipient.go, rt-10). An address is
// typed only when it equals one of these: no substring, no plus-tag, dot or suffix folding. A task's session has none: its words are its
// instructions, which a model wrote (create_standing_task), so in a task run every recipient is one nobody typed.
func ownerAddresses(trace string) map[string]bool {
	taintMu.Lock()
	defer taintMu.Unlock()
	session := boundSessionLocked(trace)
	if session == "" || strings.HasPrefix(session, "task:") {
		return nil
	}
	log := ownerWords[SessionKey(session)]
	if log == nil {
		return nil
	}
	out := map[string]bool{}
	for _, said := range log.said {
		for _, found := range reTypedAddress.FindAllString(said, -1) {
			if a, err := mail.ParseAddress(strings.TrimRight(found, ".")); err == nil {
				out[string(fold(a.Address))] = true // A to Z only, as the rule compares
			}
		}
	}
	return out
}

// ownerTypedHost reports whether the owner named `host`, or a domain it is under, in anything the owner typed in `trace`'s chat: as a URL or as a
// bare name ("read news.example.org"). Case and a leading "www." aside.
func ownerTypedHost(trace, host string) bool {
	if host == "" {
		return false
	}
	taintMu.Lock()
	defer taintMu.Unlock()
	session := boundSessionLocked(trace)
	log := ownerWords[SessionKey(session)]
	if session == "" || log == nil {
		return false
	}
	for _, said := range log.said {
		for _, word := range strings.FieldsFunc(strings.ToLower(said), func(r rune) bool { return unicode.IsSpace(r) || strings.ContainsRune("\"'<>()[]{},;!?`", r) }) {
			typed := word
			if strings.Contains(word, "://") {
				typed = linkHost(word)
			} else {
				typed, _, _ = strings.Cut(word, "/")
				typed, _, _ = strings.Cut(typed, ":")
				typed = strings.TrimPrefix(strings.TrimRight(typed, "."), "www.")
			}
			if strings.Contains(typed, ".") && (host == typed || strings.HasSuffix(host, "."+typed)) {
				return true
			}
		}
	}
	return false
}
