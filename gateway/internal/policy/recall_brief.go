package policy

import (
	"strings"
	"unicode/utf8"
)

// A BACKGROUND TASK HOLDS ITS CHAT'S RECALL ONLY WHEN ITS BRIEF CARRIES IT.
//
// The notes a search found for a turn (RecordRecall) are handed to that turn's model beside the question, and to nothing else: a task the turn
// spawns is handed its brief and no history (core/subagents/spawn.py `request_for`), so the only way a recalled note reaches the task is in the
// words of the brief its parent wrote. A task whose brief carries no word of a recalled note the owner did not type was handed none of it, and
// the chat's recall is no private read of the task: its web searches pass as a chat's that recalled nothing. A brief that does carry one, a task
// minted under a spawn this sentinel did not decide, a sentinel that restarted since the recall (the words are memory only), a recall whose words
// were not all kept, and a task that recalls a note itself, all hold the chat's recall, the direction that adds a card. Only `recalled` is
// lifted: a note the chat opened with a tool, a shell's output and a plugin's answer keep the posture a child of the chat always had.
//
// THE WORD TEST TRUSTS A STRING THE MODEL WROTE, so it is taken only from a parent nothing outside could have steered (briefSteerableLocked): once
// the chat or the spawning turn has read a page, a plugin's answer, fetched code, a note or a shell's output, an injected instruction may have
// told it to spell the recall so no word matches (base64, `N-a-d-i-a`, spaced digits), and its tasks hold the recall. A research chat that
// spawns before it reads anything is the research case, and its tasks still search with no card.
//
// The words are kept as keyed hashes (printOf, class 'w') and the text is dropped; a word is a token of the marks contract (fold, tokenize),
// one of two or more characters that is not a stopword. Every bound below forgets, so an overflow only adds a card.

const (
	// MaxRecallTextBytes is the most of a recall's text the sentinel reads; core cuts the text it sends to this (core/security/turn.py
	// RECALL_TEXT_BYTES), so a text that reaches it may have been cut, and the session's recall words are then not whole.
	MaxRecallTextBytes = 32 << 10
	// maxRecallWords is how many distinct words a session's recalls keep; past it they are not whole.
	maxRecallWords = 4096
	// maxRecallSessions is how many sessions keep recall words at once; the one written longest ago goes first, and its tasks then hold the recall.
	maxRecallSessions = 128
	// maxSpawnBriefs is how many spawns' verdicts are kept at once; the oldest goes first, and a task minted under it then holds the recall.
	maxSpawnBriefs = 4096
)

// recallStopwords are core's (core/memory/domain/fts.py STOPWORDS): words every brief and every note has, which say nothing of what was recalled.
var recallStopwords = func() map[string]bool {
	out := map[string]bool{}
	for _, w := range []string{
		"a", "an", "the", "and", "or", "but", "if", "of", "to", "in", "on", "at", "for", "with", "from", "by", "as", "is", "are", "was", "were", "be",
		"been", "being", "do", "does", "did", "doing", "have", "has", "had", "my", "me", "i", "you", "your", "it", "its", "this", "that", "these",
		"those", "what", "which", "who", "whom", "how", "when", "where", "why", "can", "could", "should", "would", "will", "shall", "may", "might",
		"must", "about", "test", "save", "note", "check", "task", "one", "two",
	} {
		out[w] = true
	}
	return out
}()

type recallLog struct {
	words map[uint64]struct{}
	// values are the IDs, long numbers and addresses the recalls handed over, print to class (recall_values.go).
	values map[uint64]byte
	whole  bool // false once a text was cut, a recall came with no text, or the bound was reached
	// outside is set once a recall handed over a line labelled [outside] or [tainted-derived]: its words were chosen outside, so a brief
	// written after it may have been steered by it (briefSteerableLocked).
	outside bool
	at      int64 // unix millis of the last recall, runGrantClock()
}

type spawnBrief struct {
	carries bool
	at      int64
}

// Guarded by taintMu, beside the session posture they qualify.
var (
	recallWords = map[string]*recallLog{} // SessionKey -> the words its recalls handed over
	spawnBriefs = map[string]spawnBrief{} // spawnKey(parent, span) -> whether that spawn's brief carries a recalled word
)

func spawnKey(parent, span string) string { return parent + "\x00" + span }

// recallTokens is each word of `text` a recall or a brief is compared by, once.
func recallTokens(text string) [][]byte {
	var out [][]byte
	seen := map[string]bool{}
	for _, tok := range tokenize(fold(text)) {
		w := string(tok)
		if len(tok) < 2 || recallStopwords[w] || seen[w] {
			continue
		}
		seen[w] = true
		out = append(out, tok)
	}
	return out
}

// keepRecallWordsLocked adds the words of a recall's `text` to `key`'s log, and marks it `outside` when any line was labelled from outside. A
// recall with no text, a text at the cut and a log at its bound leave the log not whole. Caller holds taintMu.
func keepRecallWordsLocked(key, text string, outside bool) {
	log := recallWords[key]
	if log == nil {
		if len(recallWords) >= maxRecallSessions {
			oldest, oldestAt := "", int64(0)
			for k, l := range recallWords {
				if oldest == "" || l.at < oldestAt {
					oldest, oldestAt = k, l.at
				}
			}
			delete(recallWords, oldest)
		}
		log = &recallLog{words: map[uint64]struct{}{}, whole: true}
		recallWords[key] = log
	}
	log.at = runGrantClock().UnixMilli()
	log.outside = log.outside || outside
	// Core drops a character its cut split (decode "ignore"), so a cut text arrives up to UTFMax-1 bytes short of the limit: anything that
	// near it is read as cut, never whole.
	if text == "" || len(text) > MaxRecallTextBytes-utf8.UTFMax {
		log.whole = false
	}
	keepRecallValuesLocked(log, text)
	for _, tok := range recallTokens(text) {
		if len(log.words) >= maxRecallWords {
			log.whole = false
			return
		}
		log.words[printOf('w', tok)] = struct{}{}
	}
}

// briefCarriesRecallLocked says whether a brief `text` written by `trace` may carry what its chat's search handed over: the chat recalled a note
// and the brief has a word of it the owner did not type there, or the chat's recall words are not whole, or the brief may have been steered
// (briefSteerableLocked). False for a chat that recalled nothing.
// Caller holds taintMu.
func briefCarriesRecallLocked(trace, text string) bool {
	session := boundSessionLocked(trace)
	if session == "" || !sessionPosture[SessionKey(session)].recalled {
		return false
	}
	log := recallWords[SessionKey(session)]
	if log == nil || !log.whole || briefSteerableLocked(trace, session) {
		return true
	}
	typed := map[string]bool{}
	if said := ownerWords[SessionKey(session)]; said != nil {
		for _, s := range said.said {
			for _, tok := range tokenize(fold(s)) {
				typed[string(tok)] = true
			}
		}
	}
	for _, tok := range recallTokens(text) {
		if _, recalled := log.words[printOf('w', tok)]; recalled && !typed[string(tok)] {
			return true
		}
	}
	return false
}

// briefSteerableLocked says whether something outside the owner could have steered a brief `trace` writes now: the turn has a live read of rule 8's
// (taint.go: a page, a plugin, a note, a shell, a task's report), or its chat has read the web, a plugin, a note, a shell or fetched code since
// Start clean, or a recall of the chat handed over a line labelled [outside] or [tainted-derived] (an instruction planted in it may spell the
// recall so no word matches), or the ledger cannot say. A recall of the owner's own lines steers nothing: the research case. Caller holds taintMu.
func briefSteerableLocked(trace, session string) bool {
	if taintLedgerBroken || len(liveEntriesLocked(trace, runGrantClock().Add(-TaintTTL()).UnixMilli())) > 0 {
		return true
	}
	if log := recallWords[SessionKey(session)]; log != nil && log.outside {
		return true
	}
	f := sessionPosture[SessionKey(session)]
	return f.internet || f.memory || f.counted || len(f.plugins) > 0 || len(f.sources) > 0
}

// noteSpawnBrief keeps, for an allowed spawn, whether its brief carries a word of its chat's recall (briefCarriesRecallLocked), under the span
// the task is then minted beneath (/turns/child's parent_span_id).
func noteSpawnBrief(c ToolCall) {
	if !isSpawnTool(c.Tool) || c.TraceID == "" || c.SpanID == "" {
		return
	}
	var texts []string
	for _, arg := range futurePromptArguments[c.Tool] {
		texts = append(texts, wordsOfArgument(c.ToolInput[arg]))
	}
	taintMu.Lock()
	defer taintMu.Unlock()
	loadTaintLedgerLocked()
	if len(spawnBriefs) >= maxSpawnBriefs {
		oldest, oldestAt := "", int64(0)
		for k, b := range spawnBriefs {
			if oldest == "" || b.at < oldestAt {
				oldest, oldestAt = k, b.at
			}
		}
		delete(spawnBriefs, oldest)
	}
	spawnBriefs[spawnKey(c.TraceID, c.SpanID)] = spawnBrief{carries: briefCarriesRecallLocked(c.TraceID, strings.Join(texts, "\n")), at: runGrantClock().UnixMilli()}
}

// BindChildSession binds a task minted by /turns/child under `parent`'s `span` to its parent's chat (BindTraceSession), clear of the chat's
// recall when the spawn this sentinel allowed at that span wrote a brief that carries none of it.
func BindChildSession(child, parent, span string) {
	BindTraceSession(child, SessionOfTrace(parent))
	taintMu.Lock()
	defer taintMu.Unlock()
	b, bound := traceSession[child]
	brief, decided := spawnBriefs[spawnKey(parent, span)]
	if bound && decided && !brief.carries {
		b.recallFree = true
		traceSession[child] = b
	}
}

// heldFlagsLocked is the session posture `trace` runs under: its chat's, less the chat's recall for a task its brief kept clear of it. Caller holds taintMu.
func heldFlagsLocked(trace string) sessionFlags {
	session := boundSessionLocked(trace)
	if session == "" {
		return sessionFlags{}
	}
	flags := sessionPosture[SessionKey(session)]
	if traceSession[trace].recallFree {
		flags.recalled = false
	}
	return flags
}
