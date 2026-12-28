package policy

import (
	"crypto/rand"
	"encoding/hex"
	"sort"
	"strings"
	"time"
)

// THE STANDING GRANTS THE APPROVALS PAGE LISTS, AND THE ONE WAY IT TAKES ONE BACK.
//
// A grant lives in this gateway's own map and its ledger (rungrants.go), so the page reads the map
// and a revoke deletes the entry and rewrites the ledger: the next call it would have admitted is decided as if no tap
// existed, so it asks again by construction. Nothing in this file writes a grant — the one
// writer is spendTap, after a tagged tap was burned — and a revoke can only take away, like a
// release.

// ScopeTask is the scope of a grant minted with TaskGrantTTL: a background task's, which core
// releases when the task settles. ScopeChat is one minted with SessionGrantTTL: a private mark allowed in a chat, which covers that
// chat until Start clean and for at most that long. Every other grant is ScopeRun, the run's own.
const (
	ScopeTask = "task"
	ScopeChat = "chat"
)

// grantShown is the tool and target the card named, in the words it showed them.
type grantShown struct {
	tool   string
	target string
}

// shownTargetKeys are the arguments a card names a call by, in the order it looks for one.
var shownTargetKeys = []string{"command", "path", "file_path", "url", "to", "query", "slug", "name"}

func shownFor(c ToolCall) grantShown {
	for _, key := range shownTargetKeys {
		if v, ok := c.ToolInput[key].(string); ok && strings.TrimSpace(v) != "" {
			first, _, _ := strings.Cut(strings.TrimSpace(v), "\n")
			return grantShown{tool: c.Tool, target: first}
		}
	}
	return grantShown{tool: c.Tool}
}

// forKey narrows what a grant shows to what its key admits: a host grant admits a host, not
// the one url the card was about.
func (s grantShown) forKey(what string) grantShown {
	if kind, host, _ := strings.Cut(what, ":"); kind == "host" {
		return grantShown{tool: s.tool, target: host}
	}
	return s
}

func (s grantShown) words() string {
	if s.target == "" {
		return s.tool
	}
	return s.tool + " · " + s.target
}

// scopeOfLifetime is the scope a grant was minted for, read from the lifetime it was given:
// grantLifetime gives a background task's call TaskGrantTTL and every other call RunGrantTTL, and a mark given in a chat has SessionGrantTTL.
func scopeOfLifetime(lasts time.Duration) string {
	switch lasts {
	case TaskGrantTTL:
		return ScopeTask
	case SessionGrantTTL:
		return ScopeChat
	}
	return ScopeRun
}

// newGrantID is a grant's stable id for the page: random, so it says nothing about the run key
// or the call, and a caller cannot guess one it was not shown.
func newGrantID() string {
	b := make([]byte, 8)
	_, _ = rand.Read(b)
	return hex.EncodeToString(b)
}

// LiveGrant is one standing grant as the Approvals page lists it. Times are unix millis.
type LiveGrant struct {
	ID        string
	What      string
	Tool      string
	Target    string
	Scope     string
	GrantedAt int64
	Until     int64
	// ApprovalID is the console's id for the approval that was tapped; LastUsed is unix millis
	// of the latest call the grant covered, 0 when it has covered none.
	ApprovalID string
	LastUsed   int64
}

// LiveGrants lists every grant still in force, oldest first, pruning the expired ones it meets.
func LiveGrants() []LiveGrant {
	lockRunGrants()
	defer runGrantsMu.Unlock()
	now := runGrantClock()
	out := []LiveGrant{}
	for key, g := range runGrants {
		if now.After(g.until) {
			delete(runGrants, key)
			continue
		}
		if g.scope == followedScope {
			continue
		}
		out = append(out, LiveGrant{ID: g.id, What: g.shown.words(), Tool: g.shown.tool,
			Target: g.shown.target, Scope: g.scope, GrantedAt: g.grantedAt,
			Until: g.until.UnixMilli(), ApprovalID: g.approvalID, LastUsed: g.lastUsed})
	}
	sort.Slice(out, func(i, j int) bool {
		if out[i].GrantedAt != out[j].GrantedAt {
			return out[i].GrantedAt < out[j].GrantedAt
		}
		return out[i].ID < out[j].ID
	})
	return out
}

// RevokeGrant forgets the live grant with this id, and says whether there was one. An empty,
// unknown or already-expired id revokes nothing: the caller answers 404.
func RevokeGrant(id string) bool {
	revoked, _ := RevokeGrantKept(id)
	return revoked
}

// RevokeGrantKept is RevokeGrant, and an error when the ledger could be neither rewritten nor removed: the grant is gone from
// this process but a restart would load it again, so the route must not say it was revoked.
func RevokeGrantKept(id string) (bool, error) {
	if id == "" {
		return false, nil
	}
	lockRunGrants()
	defer runGrantsMu.Unlock()
	for key, g := range runGrants {
		if g.id != id {
			continue
		}
		delete(runGrants, key)
		if err := saveRunGrantsLocked(true); err != nil {
			return false, err
		}
		return !runGrantClock().After(g.until), nil
	}
	return false, nil
}
