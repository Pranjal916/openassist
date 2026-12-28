package policy

import (
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"log"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"sync/atomic"
	"time"

	"openassist/gateway/internal/ledgerfile"
)

// "Allow for this task": a tap that covers repeats for one run and nothing after it.
//
// A run grant is written only when an approval tagged `run` is spent here; the tag is keyed by
// a secret the room does not hold, so the room cannot mint one. It admits the same call (by
// fingerprint) or, for a fetch, the same host, for the trace the tap was given in. The run key
// is usually the trace, but a `spawn`'s "Allow web for this task" is written under
// `sub:<parent trace>:<spawn span>` because the task has no trace yet (subagents.go).
//
// GRANTS OUTLIVE A RESTART in `<audit-dir>/run-grants`, beside the taint ledger: the whole map,
// rewritten through ledgerfile.WriteFile after every grant, release and revoke, read back once per
// process without what has expired. Only this process writes it, from a tap it verified, so it is
// never rebuilt from core's approvals table, whose rows the room can write. A ledger that cannot be
// read loads nothing, and a release that cannot be written removes the file: either costs a tap,
// neither keeps a grant the owner took back. The page links a chat opened (picked_link.go) are counts that only narrow, so they live in
// their own `followed-links` file, which a failed rewrite leaves as it was: a stale count asks sooner, and none is lost to a removal.
//
// A background task's grants end when core says the task settled (`POST /grants/release`,
// ReleaseRunGrants), with TaskGrantTTL as the backstop, sized to how long a task can wait. The
// conversation's own run is released by nobody, so RunGrantTTL bounds it. grantLifetime reads
// which from the call the owner tapped; only a capability can claim a parent, since the
// standing bearer is refused (trace-needs-capability) when it carries one.

// ScopeRun is the scope that widens a tap to the run: the same call, or a host, may repeat for the rest of it.
const ScopeRun = "run"

// ScopeMark is the scope of a tap on a private-data card that names a mark: that call, and a grant on that one mark for the chat (or, outside a
// chat, the run). The console offers it only on a private-data card and signs it like `run`, so a tap on any other card can never mint the grant (private.go).
const ScopeMark = "mark"

// The run grant's lifetime is the owner's, `run_grant_ttl_secs` in config/policy.json, handed
// in by main and by a reload through SetRunGrantTTLSecs. A file without the key, or outside
// [MinRunGrantTTLSecs, MaxRunGrantTTLSecs], is refused at load naming it. There is no default:
// a process reading the bound before it is set stops loudly. Taint does not follow it
// (TaintTTL).
const (
	MinRunGrantTTLSecs = 60
	MaxRunGrantTTLSecs = 86400
)

var runGrantTTLSecs atomic.Int64

func checkRunGrantTTLSecs(n int) error {
	if n < MinRunGrantTTLSecs || n > MaxRunGrantTTLSecs {
		return fmt.Errorf("run_grant_ttl_secs is required and must be an integer from %d to %d, "+
			"got %d", MinRunGrantTTLSecs, MaxRunGrantTTLSecs, n)
	}
	return nil
}

// SetRunGrantTTLSecs makes the policy's bound the live one. A refused value leaves the live one
// untouched, so a reload that fails keeps the old policy and the old bound together.
func SetRunGrantTTLSecs(n int) error {
	if err := checkRunGrantTTLSecs(n); err != nil {
		return err
	}
	runGrantTTLSecs.Store(int64(n))
	return nil
}

// RunGrantTTL is how long a grant on the conversation's own run may stand.
func RunGrantTTL() time.Duration {
	n := runGrantTTLSecs.Load()
	if n == 0 {
		panic("policy: SetRunGrantTTLSecs was not called; run_grant_ttl_secs comes from policy.json")
	}
	return time.Duration(n) * time.Second
}

// MinTaintTTL is the floor under TaintTTL: rule 8's ask outlives a short grant, so the owner's
// grant knob may tighten grants without dropping taint sooner. A turn that outruns TaintTTL
// (routing max_wall_clock_s is 1800) loses its taint at the bound.
const MinTaintTTL = 20 * time.Minute

// TaintTTL is how long a read keeps a trace tainted: the grant bound, but never under MinTaintTTL.
func TaintTTL() time.Duration {
	if t := RunGrantTTL(); t > MinTaintTTL {
		return t
	}
	return MinTaintTTL
}

// TaskGrantTTL outlasts the longest one card can hold a background task (a day, plus the hour
// the sweep that expires it may take). Only for grants core releases when the task settles; a
// task that parks again past it is asked again.
const TaskGrantTTL = 25 * time.Hour

// SessionGrantTTL bounds a grant on a private mark given in a chat (private.go): the chat has no end this process sees, so
// Start clean releases it by `session:<id>`, and past this bound the mark asks again.
const SessionGrantTTL = 7 * 24 * time.Hour

func grantLifetime(p *Policy, c ToolCall) time.Duration {
	if p.isSubagentCall(c) {
		return TaskGrantTTL
	}
	return RunGrantTTL()
}

// grant is one run-scoped admission. `grantedAt` is when it was minted, for rule 8's
// narrowing: a grant minted before the trace's first taint does not cover a send or a write
// (see alreadyGrantedForRun, approvals.go). `id`, `shown` and `scope` are what the Approvals
// page lists (grantlist.go), written at mint time because a key carries only a fingerprint.
type grant struct {
	grantedAt int64 // unix millis, runGrantClock() — shared with taint.go's own clock
	until     time.Time
	id        string
	shown     grantShown
	scope     string
	// approvalID is the console's id for the approval that was tapped: the Approvals page
	// resolves who decided it from the ledger, so the gateway holds an id and never a name.
	approvalID string
	// lastUsed is unix millis of the latest call this grant covered; 0 is never.
	lastUsed int64
}

var (
	runGrantsMu     sync.Mutex
	runGrants       = map[string]grant{}
	runGrantsDir    string
	runGrantsLoaded bool
	// runGrantClock is "now" for a grant's expiry. A variable so a test can park a run for
	// an afternoon without waiting one.
	runGrantClock = time.Now
)

// runKeySep joins a run key to what it admits, so one key's grants are the entries that start
// with the key and this.
const runKeySep = "\x00"

func runGrantKey(trace, what string) string { return trace + runKeySep + what }

// grantForRun records that `what` (a fingerprint or a host) may repeat under this run key, for
// as long as `lasts` unless the run is released first. `shown` is the tool and target the card
// named. Its one caller is spendTap: a source-tree wall (tests/security) holds that.
func grantForRun(trace, what string, lasts time.Duration, shown grantShown, approvalID string) {
	if trace == "" || what == "" {
		return
	}
	lockRunGrants()
	defer runGrantsMu.Unlock()
	now := runGrantClock()
	runGrants[runGrantKey(trace, what)] = grant{grantedAt: now.UnixMilli(), until: now.Add(lasts),
		id: newGrantID(), shown: shown.forKey(what), scope: scopeOfLifetime(lasts),
		approvalID: approvalID}
	saveRunGrantsLocked(false)
}

// noteGrantUsed records that the grant under this key covered a call just now. Called by Decide
// for the grants (request.used) an allow it returns rested on, so the page's "last used" is the
// latest call a grant answered for and a grant nothing has repeated under stays at never.
func noteGrantUsed(trace, what string) {
	lockRunGrants()
	defer runGrantsMu.Unlock()
	key := runGrantKey(trace, what)
	if g, ok := runGrants[key]; ok {
		g.lastUsed = runGrantClock().UnixMilli()
		runGrants[key] = g
	}
}

func grantedForRun(trace, what string) bool {
	_, ok := grantedAtForRun(trace, what)
	return ok
}

// grantedAtForRun reports when an earlier tap in this trace granted `what`, and whether that
// grant is still live, pruning it first if not. The millis share taint's clock
// (runGrantClock), so `alreadyGrantedForRun` can compare them directly.
func grantedAtForRun(trace, what string) (grantedAt int64, ok bool) {
	if trace == "" || what == "" {
		return 0, false
	}
	lockRunGrants()
	defer runGrantsMu.Unlock()
	g, found := runGrants[runGrantKey(trace, what)]
	if !found {
		return 0, false
	}
	if runGrantClock().After(g.until) {
		delete(runGrants, runGrantKey(trace, what))
		return 0, false
	}
	return g.grantedAt, true
}

// ReleaseRunGrants forgets every grant written under each named run key, and says how many.
// An empty key names nothing: it must not become the prefix every grant shares. It can only
// take away, which is why its route needs nothing but the bearer.
func ReleaseRunGrants(keys []string) int {
	lockRunGrants()
	defer runGrantsMu.Unlock()
	released, dropped := 0, false
	for _, key := range keys {
		if key == "" {
			continue
		}
		prefix := key + runKeySep
		for entry, g := range runGrants {
			if strings.HasPrefix(entry, prefix) {
				delete(runGrants, entry)
				dropped = true
				if g.scope != followedScope {
					released++
				}
			}
		}
	}
	if dropped {
		saveRunGrantsLocked(true)
	}
	return released
}

// ForgetRunGrants drops every grant, on disk and in memory. Only for tests.
func ForgetRunGrants() {
	runGrantsMu.Lock()
	defer runGrantsMu.Unlock()
	runGrants, runGrantsLoaded = map[string]grant{}, false
	for _, path := range []string{runGrantsPath(), followedLinksPath()} {
		if path != "" {
			_ = os.Remove(path)
		}
	}
}

// setRunGrantsDir is called by SetTaintLedgerDir: the grants and the taint they are narrowed by live and move together.
func setRunGrantsDir(dir string) {
	runGrantsMu.Lock()
	defer runGrantsMu.Unlock()
	runGrantsDir, runGrantsLoaded = dir, false
}

func runGrantsPath() string {
	if runGrantsDir == "" {
		return ""
	}
	return filepath.Join(runGrantsDir, "run-grants")
}

// followedLinksPath is the ledger of the page links each chat opened (followedScope), beside the grants'.
func followedLinksPath() string {
	if runGrantsDir == "" {
		return ""
	}
	return filepath.Join(runGrantsDir, "followed-links")
}

// grantRow is one grant as the ledger holds it. Times are unix millis.
type grantRow struct {
	Key        string `json:"key"`
	GrantedAt  int64  `json:"granted_at"`
	Until      int64  `json:"until"`
	ID         string `json:"id"`
	Tool       string `json:"tool,omitempty"`
	Target     string `json:"target,omitempty"`
	Scope      string `json:"scope"`
	ApprovalID string `json:"approval,omitempty"`
}

// lockRunGrants takes runGrantsMu and reads the ledger the first time this process does. Every reader and writer of the map comes through it.
func lockRunGrants() {
	runGrantsMu.Lock()
	if runGrantsLoaded {
		return
	}
	runGrantsLoaded = true
	loadGrantLedger(runGrantsPath())
	loadGrantLedger(followedLinksPath())
}

// loadGrantLedger adds the live rows of the ledger at `path` to the map; a file that cannot be read adds none.
func loadGrantLedger(path string) {
	if path == "" {
		return
	}
	data, err := os.ReadFile(path)
	if os.IsNotExist(err) {
		return
	}
	var rows []grantRow
	if err == nil {
		err = json.Unmarshal(data, &rows)
	}
	if err != nil {
		log.Printf("openassist-gateway: the run-grants ledger (%s) could not be read, so no grant survives this restart and "+
			"those calls ask again: %v", path, err)
		return
	}
	now := runGrantClock()
	for _, row := range rows {
		until := time.UnixMilli(row.Until)
		if row.Key == "" || !strings.Contains(row.Key, runKeySep) || now.After(until) {
			continue
		}
		runGrants[row.Key] = grant{grantedAt: row.GrantedAt, until: until, id: row.ID,
			shown: grantShown{tool: row.Tool, target: row.Target}, scope: row.Scope, approvalID: row.ApprovalID}
	}
}

// saveRunGrantsLocked rewrites both ledgers from the map, and answers a write that failed. After a release or a revoke (`taking`) a grants'
// ledger that cannot be written is removed instead, since the old one still holds what was taken back; the followed-links ledger is left as
// it was, since its stale counts only ask sooner. Caller holds runGrantsMu.
func saveRunGrantsLocked(taking bool) error {
	if runGrantsDir == "" {
		return nil
	}
	var grants, followed []grantRow
	for key, g := range runGrants {
		row := grantRow{Key: key, GrantedAt: g.grantedAt, Until: g.until.UnixMilli(), ID: g.id,
			Tool: g.shown.tool, Target: g.shown.target, Scope: g.scope, ApprovalID: g.approvalID}
		if g.scope == followedScope {
			followed = append(followed, row)
		} else {
			grants = append(grants, row)
		}
	}
	return errors.Join(writeGrantLedger(runGrantsPath(), grants, taking), writeGrantLedger(followedLinksPath(), followed, false))
}

// writeGrantLedger rewrites the ledger at `path` with `rows`; when that fails and `removing`, it removes the file and answers only a remove
// that failed too.
func writeGrantLedger(path string, rows []grantRow, removing bool) error {
	if rows == nil {
		rows = []grantRow{}
	}
	data, err := json.Marshal(rows)
	if err == nil {
		if err = os.MkdirAll(filepath.Dir(path), 0o750); err == nil {
			err = ledgerfile.WriteFile(path+".tmp", path, data, 0o640)
		}
	}
	if err == nil {
		return nil
	}
	log.Printf("openassist-gateway: the run-grants ledger (%s) could not be written: %v", path, err)
	if removing {
		if rerr := os.Remove(path); rerr != nil && !os.IsNotExist(rerr) {
			log.Printf("openassist-gateway: the run-grants ledger could not be removed either, so a grant taken back may return "+
				"after a restart: %v", rerr)
			return fmt.Errorf("the run-grants ledger could not be written (%v) or removed (%v)", err, rerr)
		}
		return nil
	}
	return err
}

// HasRunState reports whether trace carries anything this engine would call its own: a live
// run grant, taint read or handle. `/turns/child` asks it so a trace already carrying state is
// not minted as fresh.
func HasRunState(trace string) bool {
	if trace == "" {
		return false
	}
	if hasLiveRunGrant(trace) {
		return true
	}
	return len(taintedSources(trace)) > 0 || hasHandles(trace)
}

func hasLiveRunGrant(trace string) bool {
	lockRunGrants()
	defer runGrantsMu.Unlock()
	prefix := trace + runKeySep
	now := runGrantClock()
	for key, g := range runGrants {
		if strings.HasPrefix(key, prefix) && now.Before(g.until) {
			return true
		}
	}
	return false
}

func fingerprintGrant(sha string) string { return "sha:" + sha }
func hostGrant(host string) string       { return "host:" + host }

// markGrantName is a grant on one private mark, apart from every other kind: allowing a mark in a chat is not allowing a host, a
// search or a call, and the reverse.
func markGrantName(mark []byte) string { return "mark:" + hex.EncodeToString(mark) }
