package policy

import (
	"fmt"
	"log"
	"regexp"
	"strings"
	"sync"
)

// The URLs the sentinel issued a trace: a URL the model typed can carry a private value out (rt-06)
// in a short path on an allowlisted host, in a host off the allowlist or in a query, so a handle is one exact URL, never a host, issued by the
// owner's message (`/turns/begin`), a page `/execute` delivered or a search it ran. They are
// not rows in `taint` (TraceTainted counts those). A handle is a permission, so losing one
// costs an ask: a row that cannot reach disk issues nothing, an unreadable ledger loads
// nothing, and a release whose row fails is still dropped from memory and the ledger rewritten from it
// (only a rewrite that fails too leaves the handle to come back at a restart before the next write, still expiring with
// RunGrantTTL).
var (
	handlesMu sync.Mutex
	handles   = map[string]map[string]int64{} // trace -> url -> issued at (unix millis)
	// pageLinks marks the handles issued only as a link in a fetched page's text (trace -> url): an address the owner typed, a search's
	// result or a fetch's own final URL is not one, and issuing it so clears the mark.
	pageLinks = map[string]map[string]bool{}
)

// Handles is the policy's `handles` block, every key required; absent, nothing is issued and nothing asks. Shipped:
// ask (a tainted turn's fetch of a URL nobody issued is a card; rt-06), 64 URLs per delivered body, 16 per owner
// message, 512 per trace. `observe` is the same rule decided as nothing: the row says `would_ask`.
type Handles struct {
	Mode            string `json:"mode"`
	URLsPerBodyMax  int    `json:"urls_per_body_max"`
	URLsPerBeginMax int    `json:"urls_per_begin_max"`
	PerTraceMax     int    `json:"per_trace_max"`
}

const (
	HandlesObserve = "observe"
	HandlesAsk     = "ask"
)

func (p *Policy) validateHandles() error {
	if h := p.Handles; h != nil && h.Mode != HandlesObserve && h.Mode != HandlesAsk {
		return fmt.Errorf("handles.mode must be %q or %q, got %q", HandlesObserve, HandlesAsk, h.Mode)
	} else if h != nil && (h.URLsPerBodyMax <= 0 || h.URLsPerBeginMax <= 0 || h.PerTraceMax <= 0) {
		return fmt.Errorf("handles.urls_per_body_max, handles.urls_per_begin_max and handles.per_trace_max "+
			"are required and must be positive integers, got %d, %d and %d",
			h.URLsPerBodyMax, h.URLsPerBeginMax, h.PerTraceMax)
	}
	return nil
}

// IssueOwnerURLs issues the URLs the console read off the owner's own message, to the turn and to its chat.
func (p *Policy) IssueOwnerURLs(trace string, urls []string) {
	if p.Handles != nil {
		issueToTraceAndChat(trace, urls, p.Handles.URLsPerBeginMax, p.Handles.PerTraceMax, false)
	}
}

// issueToTraceAndChat issues `urls` to `trace` and to the session it is bound to (`session:<id>`, which Start clean releases): an address the
// owner typed, or a link a page or a search delivered, stays issued in every later turn of the chat, where the private posture holds
// (taint_session.go, HoldsPrivate) and every other fetch asks. The session key is read before handlesMu is taken: the two locks are never nested.
func issueToTraceAndChat(trace string, urls []string, max, perTrace int, page bool) {
	issueURLs(trace, urls, max, perTrace, page)
	if session := SessionOfTrace(trace); session != "" {
		issueURLs(SessionKey(session), urls, max, perTrace, page)
	}
}

// IssueDelivered issues what a delivered answer names: `urls` (a fetch's final URL) and up to
// urls_per_body_max absolute URLs in `body` (a search's result lines).
func (p *Policy) IssueDelivered(trace string, urls []string, body string) {
	if p.Handles != nil {
		all := append(append([]string{}, urls...), absoluteURLs.FindAllString(body, -1)...)
		issueToTraceAndChat(trace, all, p.Handles.URLsPerBodyMax+len(urls), p.Handles.PerTraceMax, false)
	}
}

// IssueFetched issues what a fetched page delivered: its final URL, and up to urls_per_body_max absolute URLs in its text, marked as page
// links (pickedLink): a page chooses those, and which of them a model opens is something it can say.
func (p *Policy) IssueFetched(trace, finalURL, body string) {
	if p.Handles != nil {
		issueToTraceAndChat(trace, []string{finalURL}, 1, p.Handles.PerTraceMax, false)
		issueToTraceAndChat(trace, absoluteURLs.FindAllString(body, -1), p.Handles.URLsPerBodyMax, p.Handles.PerTraceMax, true)
	}
}

var absoluteURLs = regexp.MustCompile(`https?://[^\s"'<>()\[\]{}\\^` + "`" + `|]+`)

func issueURLs(trace string, urls []string, max, perTrace int, page bool) {
	handlesMu.Lock()
	defer handlesMu.Unlock()
	held := liveHandlesLocked(trace)
	at, seen := runGrantClock().UnixMilli(), map[string]bool{}
	var rows []handleRow
	for _, u := range urls {
		u = strings.TrimRight(u, ".,;:!?")
		_, ok := held[u]
		// A page link the owner, a search or a fetch's own answer then names too is issued again, unmarked.
		upgrade := ok && !page && pageLinks[trace][u]
		if trace != "" && u != "" && (!ok || upgrade) && !seen[u] && len(rows) < max && (upgrade || len(held)+len(rows) < perTrace) {
			seen[u] = true
			rows = append(rows, handleRow{Trace: trace, URL: u, At: at, Page: page})
		}
	}
	insertHandlesLocked(rows)
}

// insertHandlesLocked sweeps every trace's expired handles, writes the rows, then remembers them: a
// row that did not reach disk is not remembered. Caller holds handlesMu.
func insertHandlesLocked(rows []handleRow) {
	for trace := range handles {
		liveHandlesLocked(trace)
	}
	if err := appendHandleRows(rows); err != nil {
		log.Printf("openassist-gateway: %d handle(s) were not issued, so those URLs ask: %v", len(rows), err)
		return
	}
	for _, row := range rows {
		setHandleLocked(row)
	}
}

func setHandleLocked(row handleRow) {
	if handles[row.Trace] == nil {
		handles[row.Trace] = map[string]int64{}
	}
	_, had := handles[row.Trace][row.URL]
	switch {
	case row.Page && (!had || pageLinks[row.Trace][row.URL]):
		if pageLinks[row.Trace] == nil {
			pageLinks[row.Trace] = map[string]bool{}
		}
		pageLinks[row.Trace][row.URL] = true
	case !row.Page:
		delete(pageLinks[row.Trace], row.URL)
	}
	handles[row.Trace][row.URL] = row.At
}

// liveHandlesLocked loads the ledger, drops `trace`'s expired handles and answers the rest.
// Caller holds handlesMu.
func liveHandlesLocked(trace string) map[string]int64 {
	loadHandlesLedgerLocked()
	cutoff := runGrantClock().Add(-RunGrantTTL()).UnixMilli()
	for u, at := range handles[trace] {
		if at < cutoff {
			delete(handles[trace], u)
			delete(pageLinks[trace], u)
		}
	}
	if len(handles[trace]) == 0 {
		delete(handles, trace)
		delete(pageLinks, trace)
	}
	return handles[trace]
}

// Issued reports whether `url`, exactly, is a live handle of `trace` or of the chat it runs in. Exactly: a link used unchanged is issued, and
// one with a path, a query, a fragment, a login or a label the model added is a URL nobody issued.
func Issued(trace, url string) bool {
	session := SessionOfTrace(trace)
	handlesMu.Lock()
	defer handlesMu.Unlock()
	if _, ok := liveHandlesLocked(trace)[url]; ok {
		return true
	}
	_, ok := liveHandlesLocked(SessionKey(session))[url]
	return session != "" && ok
}

func hasHandles(trace string) bool {
	handlesMu.Lock()
	defer handlesMu.Unlock()
	return len(liveHandlesLocked(trace)) > 0
}

// InheritHandles copies `parent`'s live handles into a fresh `child`, each keeping its issue time.
func InheritHandles(parent, child string) {
	handlesMu.Lock()
	defer handlesMu.Unlock()
	var rows []handleRow
	for u, at := range liveHandlesLocked(parent) {
		if child != "" && child != parent {
			rows = append(rows, handleRow{Trace: child, URL: u, At: at, Page: pageLinks[parent][u]})
		}
	}
	insertHandlesLocked(rows)
}

// ReleaseHandles forgets every handle of each named trace, beside ReleaseTaint: the release rows are appended
// before memory forgets, and when the append fails the ledger is rewritten from memory at once, so a restart
// replays the release and does not bring the handle back.
func ReleaseHandles(keys []string) {
	handlesMu.Lock()
	defer handlesMu.Unlock()
	var rows []handleRow
	for _, key := range keys {
		for u := range liveHandlesLocked(key) {
			rows = append(rows, handleRow{Trace: key, URL: u}) // no `at`: a release
		}
	}
	err := appendHandleRows(rows)
	for _, key := range keys {
		delete(handles, key)
		delete(pageLinks, key)
	}
	if err != nil {
		now := "the ledger was rewritten from memory"
		if rerr := rewriteHandlesLedgerLocked(); rerr != nil {
			now = fmt.Sprintf("the ledger could not be rewritten either (%v), so a restart before the next write brings it back", rerr)
		}
		log.Printf("openassist-gateway: a handle release was not appended (%v); %s", err, now)
	}
}

// unissuedFetch reports whether the call is a `web_fetch` of a URL nobody issued, in a turn that read something itself or in a chat under the private
// posture (HoldsPrivate): every later turn of a chat that read the owner's notes, mail, a shell or a plugin is handed those results again, so the
// model can compose any URL from them in a turn that has read nothing. The rule never reads the URL for the private bytes, so no encoding beats it.
// An unreadable handle ledger issues nothing and a broken taint ledger taints every trace, so each makes a fetch one. A redirect's hop is
// never one (r.hop): the page's server named it, from a URL this rule already passed, so it carries nothing the model chose and says nothing
// by which link was opened.
func unissuedFetch(r *request) bool {
	if r.hop {
		return false
	}
	c := r.call
	url, _ := c.ToolInput["url"].(string)
	return r.policy.Handles != nil && c.Tool == localFetchToolName && (TraceTainted(c.TraceID) || HoldsPrivate(c.TraceID)) &&
		!Issued(c.TraceID, url) || pickedLink(r) != ""
}

// awaitsAHandle is unissuedFetch under `ask`, where the owner is the one to say yes: the question the egress rules step aside for, so that a fetch
// they would pass (an unlisted public host at the default `read: allow`, a URL with a query or content in it) is asked about too. Anything they refuse is
// refused first, and a fetch of an issued URL keeps their answer.
func awaitsAHandle(r *request) bool {
	return unissuedFetch(r) && r.policy.Handles.Mode == HandlesAsk
}

// decideFetchURLNotIssued is `fetch-url-not-issued`, for the fetch the egress rules leave to the end of the chain (an allowlisted host's plain path). Under
// `ask` the owner is asked, and a tap is that exact fetch (once, or for the task); under `observe` it only marks the request, and Decide writes
// `would_ask` on the row.
func decideFetchURLNotIssued(r *request) (Decision, bool) {
	if !unissuedFetch(r) {
		return Decision{}, false
	}
	if r.policy.Handles.Mode != HandlesAsk {
		r.wouldAsk = RuleFetchURLNotIssued
		return Decision{}, false
	}
	return decideUnissuedFetch(r), true
}

// decideUnissuedFetch is the answer to a fetch awaitsAHandle: allowed by a grant or a tap for this exact fetch, or a card showing it.
func decideUnissuedFetch(r *request) Decision {
	c := r.call
	url, _ := c.ToolInput["url"].(string)
	if alreadyGrantedForRun(r) {
		return Decision{
			Decision: DecisionAllow,
			Rule:     RuleApprovedForTask,
			Reason:   fmt.Sprintf("you allowed fetching %s for this task earlier in this run", capForLedger(url)),
		}
	}
	if t, ok := r.acceptTap(); ok {
		// "Allow for this task" on a picked link's card is the chat's browsing, under the key Start clean releases.
		if h, held := HeldNow(liveFingerprint(c)); held && h.Rule == RuleFetchURLNotIssued && c.ApprovalScope == ScopeRun && pickedLink(r) != "" {
			t.mark = &markAllow{key: SessionKey(SessionOfTrace(c.TraceID)), what: browseChatGrant, lasts: SessionGrantTTL,
				shown: grantShown{tool: localFetchToolName, target: "browsing in this chat"}}
		}
		return Decision{
			Decision: DecisionAllow,
			Rule:     RuleApproved,
			Reason:   fmt.Sprintf("approval #%s authorises fetching %s, once", t.id, capForLedger(url)),
		}
	}
	if why := pickedLink(r); why != "" {
		return Decision{Decision: DecisionNeedApproval, Rule: RuleFetchURLNotIssued, Reason: why}
	}
	// A TURN THAT READ NOTHING ITSELF is asked about by what its chat read: the card the turn-level rule never raised. One that read something
	// names its own reads, as it always did.
	if private := chatPrivateSources(c.TraceID); len(taintedSources(c.TraceID)) == 0 && len(private) > 0 && HoldsPrivate(c.TraceID) {
		return Decision{
			Decision: DecisionNeedApproval,
			Rule:     RuleFetchURLNotIssued,
			Reason: fmt.Sprintf("This chat has read your private data (%s). %s is no address you typed in this chat, nor a link a page or a "+
				"search in it delivered, used unchanged, so this fetch asks first; Start clean ends that", strings.Join(private, "; "), capForLedger(url)),
		}
	}
	sources := taintedSources(c.TraceID)
	if brokenTaintLedger() {
		sources = append(sources, "the taint ledger could not be trusted, so every trace asks until this gateway restarts")
	}
	return Decision{
		Decision: DecisionNeedApproval,
		Rule:     RuleFetchURLNotIssued,
		Reason: fmt.Sprintf("this turn read outside content (%s), and %s is no address from your message, a page it fetched or a search it ran, "+
			"so this fetch asks first", strings.Join(sources, "; "), capForLedger(url)),
	}
}
