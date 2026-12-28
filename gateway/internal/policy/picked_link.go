package policy

import (
	"fmt"
	"net/url"
	"strings"
)

// PICK-A-LINK: in a chat under the private posture a URL the model composed asks (unissuedFetch), but a link a fetched page
// offered, used unchanged, is issued. A page that offers one link per letter or digit then learns the owner's data from WHICH links are
// opened, a few bits a fetch, with no byte of it in any URL. So in such a chat a page link asks when its host is not one the owner typed in
// the chat, and on a host the owner did type once the chat has opened pageLinkBudget of its links. An address the owner typed, a search's result
// and a fetch's own final URL are not page links, a chat with no private read keeps no such rule, and "Allow for this task" on the card
// allows the chat's browsing until Start clean. A standing task and a job keep the rules they had.

// pageLinkBudget is how many distinct page links a private chat opens on one host the owner typed before the next asks.
const pageLinkBudget = 5

// browseChatGrant is what a run-scoped tap on a picked link's card grants under the chat's key.
const browseChatGrant = "browse:chat"

// pickedLink is the card's reason when the call is a fetch of a page link that a private chat must ask about, "" otherwise.
func pickedLink(r *request) string {
	c := r.call
	link, _ := c.ToolInput["url"].(string)
	session := SessionOfTrace(c.TraceID)
	if r.policy.Handles == nil || c.Tool != localFetchToolName || session == "" || strings.HasPrefix(session, "task:") ||
		!pageLinkOnly(c.TraceID, session, link) || !HoldsPrivate(c.TraceID) || grantedForRun(SessionKey(session), browseChatGrant) {
		return ""
	}
	host := linkHost(link)
	private := strings.Join(chatPrivateSources(c.TraceID), "; ")
	if !ownerTypedHost(c.TraceID, host) {
		return fmt.Sprintf("This chat has read your private data (%s). %s is a link a page offered, on %s, a host you did not type in this chat. "+
			"A page that offers many links can learn your data from which one is opened, so following it asks first. Allow for this task "+
			"allows browsing in this chat until Start clean", private, capForLedger(link), host)
	}
	if n := followedOn(session, host, link); n >= pageLinkBudget {
		return fmt.Sprintf("This chat has read your private data (%s), and has opened %d links pages offered on %s. A page that offers many "+
			"links can learn your data from which ones are opened, so the next asks first. Allow for this task allows browsing in this chat "+
			"until Start clean", private, n, host)
	}
	return ""
}

// pageLinkOnly reports whether `link` is issued to the trace or its chat only as a page link.
func pageLinkOnly(trace, session, link string) bool {
	handlesMu.Lock()
	defer handlesMu.Unlock()
	page := false
	for _, key := range []string{trace, SessionKey(session)} {
		if _, ok := liveHandlesLocked(key)[link]; ok {
			if !pageLinks[key][link] {
				return false
			}
			page = true
		}
	}
	return page
}

// A page link the chat opened is kept in the run-grants map and ledger (rungrants.go) under the chat's key, so a restart keeps the count
// and Start clean (ReleaseRunGrants) ends it. It admits nothing, and the Approvals page does not list it.
const (
	followedScope = "followed"
	followedName  = "followed:"
)

// followedOn is how many page links on `host` the chat has opened, not counting `link` itself (opening one again tells nothing new).
func followedOn(session, host, link string) int {
	lockRunGrants()
	defer runGrantsMu.Unlock()
	lead, now := runGrantKey(SessionKey(session), followedName), runGrantClock()
	if g, ok := runGrants[lead+link]; ok && now.Before(g.until) {
		return 0
	}
	n := 0
	for entry, g := range runGrants {
		if strings.HasPrefix(entry, lead) && now.Before(g.until) && linkHost(strings.TrimPrefix(entry, lead)) == host {
			n++
		}
	}
	return n
}

// noteFollowedLink counts an allowed fetch of a page link against its chat (RecordRead, the server layer, never Decide). It reports
// whether the count reached disk: one that did not refuses the fetch, since a restart would give the host its budget back.
func noteFollowedLink(trace, link string) bool {
	session := SessionOfTrace(trace)
	if session == "" || !pageLinkOnly(trace, session, link) {
		return true
	}
	lockRunGrants()
	defer runGrantsMu.Unlock()
	key, now := runGrantKey(SessionKey(session), followedName+link), runGrantClock()
	if g, ok := runGrants[key]; ok && now.Before(g.until) {
		return true
	}
	runGrants[key] = grant{grantedAt: now.UnixMilli(), until: now.Add(SessionGrantTTL), scope: followedScope}
	if saveRunGrantsLocked(false) != nil {
		delete(runGrants, key) // the refused fetch opened nothing, and a retry must not find it counted
		return false
	}
	return true
}

// linkHost is a URL's host, lower-cased, without a port or a leading "www.".
func linkHost(link string) string {
	u, err := url.Parse(link)
	if err != nil {
		return ""
	}
	return strings.TrimPrefix(strings.TrimSuffix(strings.ToLower(u.Hostname()), "."), "www.")
}
