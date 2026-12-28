package policy

import (
	"crypto/sha256"
	"encoding/hex"
	"slices"
	"sort"
)

// WORDS ONLY A FUTURE PROMPT READS (docs/specs/read-leak.md, "Outside words in a future prompt").
//
// A background task's report, a message nothing vouches was the owner's and a summary with no receipt are outside words the turn replays, and a web page or a search's
// results are outside words the turn read. The sentinel takes
// the prints of their words as it takes a read's (read_prints.go) and keeps them in the same session's store, but in a list of their own, under kinds that
// ONLY outside_spans.go reads: a memory write, a spawn's brief and a standing task. A search, a fetch and a plugin call look at the counted prints and never
// at these (readSnapshotOf holds none of them), so a research turn stays at no card. Because the two lists are apart:
//   - these reads never set the session's `counted` bit and never open a gap: a record of them lost is a missed card, the limit this rule already has for a
//     reworded copy, and is never read as a clean record by a sink that needs one;
//   - their budgets push out the oldest of them and never a counted read: a session keeps the thread's (maxThreadPrints) and a page's (maxWebPrints) apart, so a model that
//     fetches big pages cannot push a planted row's prints out, and every session together keeps maxStoreFuturePrints (it empties the oldest other session's future prints, never a
//     counted one: totalPrintsLocked leaves them out, and a full set of stores sends a store that holds only these first);
//   - their ordinals are their own, so a long chat that presents its thread on every turn never moves the counted ordinal that wraps into a gap.
//
// A span is registered once: its key is the digest of the words registered (a lying excerpt cannot take the place of a true one), so the same report
// presented on every turn is not hashed again and holds one ordinal. The words are never compared with a receipt's digest and never feed the owner's words.
const (
	// ReadSourceReport and ReadSourceThread are the kinds a thread presentation registers: a task's report (verified or not), and a user row that did not verify.
	ReadSourceReport = "report"
	ReadSourceThread = "thread"

	// MaxExcerptBytes is the most one span's words may be: core sends the first and last half of a longer one, and an excerpt over this is ignored, not refused.
	MaxExcerptBytes = 64 << 10
	// MaxExcerptsBytes is the most words one presentation registers, the newest spans first.
	MaxExcerptsBytes = 256 << 10
)

// The future-only bounds are variables only so a test can shrink them. maxThreadPrints is how many prints of the thread (a task's report, a row nothing vouches for) one session keeps,
// maxWebPrints how many of pages and search results (32,768 each, 256 KiB), the oldest read of the kind out first. A kind never pushes out the other's. maxStoreFuturePrints is the most
// all sessions keep together (2 MiB at 8 bytes a print, 16 MiB); past it the future prints of the oldest other session go, and they are the thread's own to present again.
var (
	maxThreadPrints      = 32768
	maxWebPrints         = 32768
	maxStoreFuturePrints = 2 << 20
)

// noteWebRead is what RecordRead tells the store of a web call it let through: the call's span, the only one a web post may be kept under (keepWeb). The poster is the agent, so what
// it sends is not what bounds the store: a span no allowed call made keeps nothing, and a span a call made holds at most one read's prints (maxReadPrints). Memory only: after a restart
// a post for an earlier call is refused, the missed card a page's words already cost then. It never sets a wait, `counted` or gap, and a span cleared when the table is full is a post refused.
func noteWebRead(trace, span, tool string, words int) {
	if !readSinkTool(tool) || trace == "" || span == "" || len(span) > maxSpanBytes {
		return // a longer span could not be posted under (RecordReadText), so it is not worth a slot
	}
	taintMu.Lock()
	defer taintMu.Unlock()
	loadTaintLedgerLocked()
	st := storeLocked(readKeyLocked(trace), countedLocked(trace), words)
	st.at = runGrantClock().UnixMilli()
	if _, known := st.webSpans[span]; !known && len(st.webSpans) >= maxReadSpans {
		clear(st.webSpans)
	}
	st.webSpans[span] = struct{}{}
}

// keepWeb is the prints of one chunk of a web read, kept as a future-only read under the call's span (so the chunks of one page share an ordinal) and returned as how many
// it added. A post for a span the sentinel did not note as a web call it let through is refused (ErrWebSpanUnknown). A post with no words (a call that failed) keeps nothing.
// It never records a wait, so a page whose post never lands is a missed card and no gap.
func keepWeb(trace string, post ReadPost, words int) (int, error) {
	prints, _ := readPrintsOf(post.Text, words)
	taintMu.Lock()
	defer taintMu.Unlock()
	loadTaintLedgerLocked()
	key := readKeyLocked(trace)
	if !readStores[key].webCall(post.Span) {
		return 0, ErrWebSpanUnknown
	}
	if len(prints) == 0 {
		return 0, nil
	}
	st := storeLocked(key, countedLocked(trace), words)
	st.at = runGrantClock().UnixMilli()
	if st.words != words {
		return 0, nil
	}
	before := len(st.future)
	st.putFutureLocked("web:"+post.Span, ReadSourceWeb, prints, true)
	added := max(len(st.future)-before, 0)
	keepFutureWithinBoundsLocked(st)
	keepWithinBoundsLocked(key, st)
	return added, nil
}

// webCall is whether the store noted a web call under `span`, nil-safe for a session that has no store.
func (st *readStore) webCall(span string) bool {
	if st == nil {
		return false
	}
	_, ok := st.webSpans[span]
	return ok
}

// futureWords is the words of one span, to be registered under a kind.
type futureWords struct{ kind, text string }

// futureKey is the key a registration is held under: the kind and the digest of the words themselves.
func futureKey(kind, text string) string {
	sum := sha256.Sum256([]byte(text))
	return kind + ":" + hex.EncodeToString(sum[:])
}

// keepFuture registers `items` for `trace`'s session, the words of each hashed once however many turns present them. It hashes outside the lock, and only what is not
// held already. It is memory only and never fails: a store that cannot hold a read drops it, and that costs a card, never a record read as clean.
func keepFuture(trace string, items []futureWords, words int) {
	if len(items) == 0 || words <= 0 || trace == "" {
		return
	}
	keys := make([]string, len(items))
	for i, it := range items {
		keys[i] = futureKey(it.kind, it.text)
	}
	taintMu.Lock()
	loadTaintLedgerLocked()
	held := readStores[readKeyLocked(trace)]
	var fresh []int
	for i := range items {
		if _, known := held.futureKey(keys[i]); !known {
			fresh = append(fresh, i)
		}
	}
	taintMu.Unlock()
	if len(fresh) == 0 {
		return
	}
	prints := make([][]uint64, len(items))
	for _, i := range fresh {
		prints[i], _ = readPrintsOf(items[i].text, words) // a text that makes more than a read may hold is cut at what it holds, and that is no gap
	}

	taintMu.Lock()
	defer taintMu.Unlock()
	loadTaintLedgerLocked()
	key := readKeyLocked(trace)
	var st *readStore
	for _, i := range fresh {
		if len(prints[i]) == 0 {
			continue
		}
		if st == nil {
			st = storeLocked(key, countedLocked(trace), words)
			st.at = runGrantClock().UnixMilli()
			if st.words != words {
				return // a reload moved the run length under a live session: these prints could not be looked up at the length the store keeps
			}
		}
		st.putFutureLocked(keys[i], items[i].kind, prints[i], false)
	}
	if st != nil {
		keepFutureWithinBoundsLocked(st)
		keepWithinBoundsLocked(key, st)
	}
}

// futureKey is the ordinal a registration key holds, nil-safe for a session that has no store.
func (st *readStore) futureKey(key string) (uint16, bool) {
	if st == nil {
		return 0, false
	}
	ord, ok := st.futureKeys[key]
	return ord, ok
}

// futureOrdinalLocked is the next ordinal no live future-only read holds. It cannot run out under the budget (every read holds a print, and the budget is far
// below 65,536), and answers false if it ever did.
func (st *readStore) futureOrdinalLocked() (uint16, bool) {
	for tries := 0; tries < 1<<16; tries++ {
		ord := uint16(st.futureNext)
		st.futureNext++
		if _, busy := st.futureReads[ord]; !busy {
			return ord, true
		}
	}
	return 0, false
}

// putFutureLocked adds `prints` (untagged, sorted) to the read held under `key`, making the read if there is none. `extend` is a later chunk of a read that is
// already held (a page posted in pieces); without it a key already held is left alone. A read holds at most maxReadPrints, and the rest is dropped without a gap.
func (st *readStore) putFutureLocked(key, kind string, prints []uint64, extend bool) {
	ord, known := st.futureKeys[key]
	if known && !extend {
		return
	}
	if !known {
		var ok bool
		if ord, ok = st.futureOrdinalLocked(); !ok {
			return
		}
		st.futureReads[ord] = &readInfo{kind: kind, key: key, age: st.futureNext}
		st.futureKeys[key] = ord
	}
	info := st.futureReads[ord]
	prints = prints[:min(len(prints), max(maxReadPrints-info.n, 0))]
	tagged := make([]uint64, len(prints))
	for i, p := range prints {
		tagged[i] = p | uint64(ord)
	}
	slices.Sort(tagged)
	before := len(st.future)
	st.future = mergePrints(st.future, tagged)
	info.n += len(st.future) - before
	if info.n == 0 {
		delete(st.futureReads, ord)
		delete(st.futureKeys, key)
	}
}

// keepFutureWithinBoundsLocked takes the oldest future-only reads of a kind out until that kind's budget holds: the web's apart from the thread's, so neither can push out the other's.
// Nothing it takes sets gap, and nothing it takes is a counted read.
func keepFutureWithinBoundsLocked(st *readStore) {
	for _, web := range []bool{true, false} {
		limit := maxThreadPrints
		if web {
			limit = maxWebPrints
		}
		for futureHeldLocked(st, web) > limit {
			var oldest uint16
			var oldestAge uint32
			found := false
			for ord, info := range st.futureReads {
				if (info.kind == ReadSourceWeb) == web && (!found || info.age < oldestAge) {
					oldest, oldestAge, found = ord, info.age, true
				}
			}
			if !found {
				break
			}
			dropFutureReadLocked(st, oldest)
		}
	}
}

// futureHeldLocked is how many prints the session's future-only reads of one kind hold: the web's, or the thread's.
func futureHeldLocked(st *readStore, web bool) int {
	n := 0
	for _, info := range st.futureReads {
		if (info.kind == ReadSourceWeb) == web {
			n += info.n
		}
	}
	return n
}

func dropFutureReadLocked(st *readStore, ord uint16) {
	st.future = slices.DeleteFunc(slices.Clone(st.future), func(p uint64) bool { return uint16(p) == ord })
	delete(st.futureKeys, st.futureReads[ord].key)
	delete(st.futureReads, ord)
}

// keepStoresFutureWithinBoundsLocked empties the future-only prints of the oldest other session until all sessions together are within maxStoreFuturePrints. `except` is the session
// being written, which keeps its own. A counted read is never touched, and a session whose thread prints were emptied has them again at its next presentation.
func keepStoresFutureWithinBoundsLocked(except string) {
	for {
		total, oldest, oldestAt := 0, "", int64(0)
		for key, st := range readStores {
			total += len(st.future)
			if key != except && len(st.future) > 0 && (oldest == "" || st.at < oldestAt) {
				oldest, oldestAt = key, st.at
			}
		}
		if total <= maxStoreFuturePrints || oldest == "" {
			return
		}
		st := readStores[oldest]
		st.future, st.futureNext = nil, 0
		clear(st.futureReads)
		clear(st.futureKeys)
	}
}

// inheritFutureLocked gives a fork the parent's future-only reads, renumbered into the fork's own ordinals and in the order they came in. A fork is never a way to
// a clean session: the parent's thread is presented again on the fork's first turn, and what was read from the web cannot be.
func inheritFutureLocked(parent, st *readStore) {
	ords := make([]uint16, 0, len(parent.futureReads))
	for ord := range parent.futureReads {
		ords = append(ords, ord)
	}
	sort.Slice(ords, func(i, j int) bool { return parent.futureReads[ords[i]].age < parent.futureReads[ords[j]].age })
	renumber := map[uint16]uint16{}
	for _, ord := range ords {
		fresh, ok := st.futureOrdinalLocked()
		if !ok {
			break
		}
		info := parent.futureReads[ord]
		st.futureReads[fresh] = &readInfo{kind: info.kind, plugin: info.plugin, key: info.key, age: st.futureNext}
		st.futureKeys[info.key] = fresh
		renumber[ord] = fresh
	}
	moved := make([]uint64, 0, len(parent.future))
	for _, p := range parent.future {
		if mapped, ok := renumber[uint16(p)]; ok {
			moved = append(moved, p&^0xFFFF|uint64(mapped))
			st.futureReads[mapped].n++
		}
	}
	slices.Sort(moved)
	st.future = mergePrints(st.future, moved)
	keepFutureWithinBoundsLocked(st)
}

// futureSnapshotOf is readSnapshotOf with the future-only reads in it: what a future prompt's call is looked up against, and nothing else is.
func futureSnapshotOf(trace string) readSnapshot { return snapshotOf(trace, true) }

// info is what a candidate's ordinal was, in whichever list it was found.
func (s readSnapshot) info(c readCandidate) readInfo {
	if c.future {
		return s.futureReads[c.ordinal]
	}
	return s.reads[c.ordinal]
}
