package policy

import (
	"crypto/rand"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io/fs"
	"log"
	"os"
	"path/filepath"
	"regexp"
	"slices"
	"strings"
	"sync"
	"time"
)

// A PARKED CALL IS THE SENTINEL'S OWN RECORD OF WHAT IT ASKED (docs/specs/park-resume.md).
//
// A task that reaches an Ask in the night does not stop. The sentinel writes the exact call to `<audit>/parked/<id>.json`, tells the
// run "parked, carry on without it", and the run finishes. In the morning the owner's tap runs that one call, once, with no model
// involved. The park file is the truth: the agent has no mount of this directory, the console reads it and cannot write it, and the
// approval row the console shows is display, checked against the file before anything acts on it. No checkpoint is ever read, so no
// forged resume is possible.
//
// WHAT CAN PARK: a plugin tool's pause at depth 0, from a task principal, whose card can show it, and nothing else. A
// private-data pause never parks. A call under a perform capability never parks (docs/specs/park-resume.md, "What can park"). The bounds ("Lifetime and bounds") keep one looping task from
// filling every slot for 72 hours.

// TaskLegPrefix starts the trace id of a task's occurrence: task-leg:<id>. The console names it, and a mint naming such a trace says
// which task it is for (server/jobs.go).
const TaskLegPrefix = "task-leg:"

// ParkLifetime is how long a park stays open: a weekend. A daily task parks again anyway.
const ParkLifetime = 72 * time.Hour

// The bounds on open parks ("Lifetime and bounds"): per run, per task, and in all.
const (
	MaxParksPerRun  = 10
	MaxParksPerTask = 10
	MaxParksOpen    = 30
)

const (
	parksDirName = "parked"
	parkSpentExt = ".spent"
	parkJSONExt  = ".json"
)

// parkIDRE is the shape of an id the sentinel makes: it names a file, so nothing else may.
var parkIDRE = regexp.MustCompile(`^park-[0-9a-f]{20}$`)

// Park is one parked call, as the file holds it. The id is the sentinel's, never the span the agent chose.
type Park struct {
	ID    string `json:"id"`
	Task  string `json:"task"`
	Trace string `json:"trace_id"`
	Span  string `json:"span_id"`
	Ns    string `json:"ns"`
	Tool  string `json:"tool"`
	Cwd   string `json:"cwd,omitempty"`
	// InputSHA256 is the fingerprint of tool, arguments, namespace and place: what an approval binds.
	InputSHA256 string `json:"input_sha256"`
	// Rule and Reason are the sentinel's: the rule that asked and the sentence it gave. The model's own explanation is not kept (rt-49).
	Rule   string `json:"rule"`
	Reason string `json:"reason"`
	// Action is the rendering the card shows, tied to the digest by PreviewMAC.
	Action     string         `json:"action"`
	PreviewMAC string         `json:"preview_mac,omitempty"`
	Input      map[string]any `json:"input"`
	// Sources are the names of what the run had read when it parked ("What the card says"), taken from the run-long list and not cut at TaintTTL.
	// ReadMemory and ReadInternet are the session's posture flags, which have no TTL: a run that read anything says so even when the
	// names were lost.
	Sources      []string `json:"sources"`
	ReadMemory   bool     `json:"read_memory,omitempty"`
	ReadInternet bool     `json:"read_internet,omitempty"`
	TsMs         int64    `json:"ts_ms"`
	ExpiresMs    int64    `json:"expires_ms"`
}

// ParkRefusal is why a park was not filed. The call is refused, and the run is told why.
type ParkRefusal struct{ Why string }

func (e *ParkRefusal) Error() string { return e.Why }

var (
	parksMu     sync.Mutex
	parksDir    string // the audit directory; the files live in its `parked/`
	parksLoaded bool
	// parksUnreadable is set when the directory could be neither listed nor created: a gateway that cannot count the open parks files
	// none, since the bounds are what keep a looping task from filling every slot.
	parksUnreadable error
	parksByID       = map[string]Park{}
	parkClock       = time.Now
	// spentParks and voidedTaps are this process's memory of single use. The file `<id>.spent` is the durable record; the map answers when no
	// directory is configured, and voidedTaps (park id + "/" + approval id) are the taps a settle has taken back, so a presentation already
	// past its checks cannot spend after the card has said what happened.
	spentParks = map[string]bool{}
	voidedTaps = map[string]bool{}
)

// SetParksDir names the audit directory the park files live under, called from main beside SetHoldsDir. Empty keeps parks in memory
// only, which is what a test runs with.
func SetParksDir(dir string) {
	parksMu.Lock()
	defer parksMu.Unlock()
	parksDir = dir
	parksLoaded = false
	parksUnreadable = nil
	parksByID = map[string]Park{}
	spentParks = map[string]bool{}
	voidedTaps = map[string]bool{}
}

func parkPath(id, ext string) string {
	if parksDir == "" {
		return ""
	}
	return filepath.Join(parksDir, parksDirName, id+ext)
}

// loadParksLocked reads the directory once per process. A file this build cannot read is skipped (it opens nothing), and a directory
// it cannot list leaves the gateway filing no park. Caller holds parksMu.
func loadParksLocked() {
	if parksLoaded {
		return
	}
	parksLoaded = true
	if parksDir == "" {
		return
	}
	dir := filepath.Join(parksDir, parksDirName)
	entries, err := os.ReadDir(dir)
	if err != nil {
		if !errors.Is(err, fs.ErrNotExist) {
			parksUnreadable = fmt.Errorf("listing the parked calls (%s): %w", dir, err)
			log.Printf("openassist-gateway: %v; no call can be parked until this is fixed", parksUnreadable)
		}
		return
	}
	for _, entry := range entries {
		name := entry.Name()
		id, isJSON := strings.CutSuffix(name, parkJSONExt)
		if !isJSON || !entry.Type().IsRegular() || !parkIDRE.MatchString(id) {
			continue
		}
		raw, err := os.ReadFile(filepath.Join(dir, name))
		if err != nil {
			continue
		}
		var park Park
		if json.Unmarshal(raw, &park) != nil || park.ID != id || park.InputSHA256 == "" {
			continue
		}
		parksByID[id] = park
	}
}

func openLocked(p Park, now int64) bool { return now < p.ExpiresMs }

// ParkedNow is the open park with this id: filed by this gateway and not past its lifetime.
func ParkedNow(id string) (Park, bool) {
	if !parkIDRE.MatchString(id) {
		return Park{}, false
	}
	parksMu.Lock()
	defer parksMu.Unlock()
	loadParksLocked()
	p, ok := parksByID[id]
	if !ok || !openLocked(p, parkClock().UnixMilli()) {
		return Park{}, false
	}
	return p, true
}

// OpenParks are the parks still open, oldest first.
func OpenParks() []Park {
	parksMu.Lock()
	defer parksMu.Unlock()
	loadParksLocked()
	now := parkClock().UnixMilli()
	var out []Park
	for _, p := range parksByID {
		if openLocked(p, now) {
			out = append(out, p)
		}
	}
	slices.SortFunc(out, func(a, b Park) int { return int(a.TsMs - b.TsMs) })
	return out
}

// OpenParkFor is the open park filed for this exact call of this trace: the one a tap on that call is for.
func OpenParkFor(trace, span, fingerprint string) (Park, bool) {
	for _, p := range OpenParks() {
		if p.Trace == trace && p.Span == span && p.InputSHA256 == fingerprint {
			return p, true
		}
	}
	return Park{}, false
}

// parkBoundsLocked is why this park may not be filed, or "". Caller holds parksMu.
func parkBoundsLocked(task, trace, fingerprint string, now int64) string {
	var run, forTask, all int
	for _, p := range parksByID {
		if !openLocked(p, now) {
			continue
		}
		all++
		if p.Task == task {
			forTask++
			if p.InputSHA256 == fingerprint {
				return "this exact call is already waiting for the owner as a card, so it was not parked a second time"
			}
		}
		if p.Trace == trace {
			run++
		}
	}
	switch {
	case run >= MaxParksPerRun:
		return fmt.Sprintf("this run has already parked %d calls, which is the most one run may leave for the owner", MaxParksPerRun)
	case forTask >= MaxParksPerTask:
		return fmt.Sprintf("this task already has %d calls waiting for the owner, which is the most one task may leave", MaxParksPerTask)
	case all >= MaxParksOpen:
		return fmt.Sprintf("%d calls are already waiting for the owner, which is the most this machine holds at once", MaxParksOpen)
	}
	return ""
}

// parkRefusalFor reads the bounds for Decide, which files nothing: the same test FilePark runs under its lock.
func parkRefusalFor(task, trace, fingerprint string) string {
	parksMu.Lock()
	defer parksMu.Unlock()
	loadParksLocked()
	if parksUnreadable != nil {
		return "the sentinel cannot read its own record of parked calls, so it files none"
	}
	return parkBoundsLocked(task, trace, fingerprint, parkClock().UnixMilli())
}

func newParkID() (string, error) {
	raw := make([]byte, 10)
	if _, err := rand.Read(raw); err != nil {
		return "", fmt.Errorf("making a park id: %w", err)
	}
	return "park-" + hex.EncodeToString(raw), nil
}

// FilePark records a parked call: it takes the bounds again under its own lock, makes the id, and writes the file through a temp name and a
// rename, synced, so a reader finds nothing or the whole record. The returned park carries the id and the times. An error is a call the
// sentinel refuses as unrecorded: nothing was parked.
func FilePark(p Park) (Park, error) {
	// A park names the call it is for or it is not a park: a perform capability confined to nothing is not a confinement.
	if p.Task == "" || p.Trace == "" || p.Span == "" || p.Tool == "" || p.InputSHA256 == "" {
		return Park{}, errors.New("a park names its task, trace, span, tool and call fingerprint, and this one did not")
	}
	parksMu.Lock()
	defer parksMu.Unlock()
	loadParksLocked()
	if parksUnreadable != nil {
		return Park{}, parksUnreadable
	}
	now := parkClock()
	if why := parkBoundsLocked(p.Task, p.Trace, p.InputSHA256, now.UnixMilli()); why != "" {
		return Park{}, &ParkRefusal{Why: why}
	}
	id, err := newParkID()
	if err != nil {
		return Park{}, err
	}
	p.ID, p.TsMs, p.ExpiresMs = id, now.UnixMilli(), now.Add(ParkLifetime).UnixMilli()
	if err := writeParkLocked(p); err != nil {
		return Park{}, err
	}
	parksByID[id] = p
	return p, nil
}

// writeParkLocked is the file, made the way WriteHeld makes the spool: 0750 directory, 0640 file (the console reads it through the group),
// a temp name in the same directory and a rename. Memory-only without a directory.
func writeParkLocked(p Park) error {
	path := parkPath(p.ID, parkJSONExt)
	if path == "" {
		return nil
	}
	dir := filepath.Dir(path)
	if err := os.MkdirAll(dir, 0o750); err != nil {
		return fmt.Errorf("creating the parked-calls directory: %w", err)
	}
	body, err := json.Marshal(p)
	if err != nil {
		return fmt.Errorf("rendering a parked call: %w", err)
	}
	temp, err := os.CreateTemp(dir, ".park-*")
	if err != nil {
		return fmt.Errorf("creating a parked call's temp file: %w", err)
	}
	name := temp.Name()
	fail := func(what string, err error) error {
		_ = temp.Close()
		_ = os.Remove(name)
		return fmt.Errorf("%s: %w", what, err)
	}
	if err := temp.Chmod(0o640); err != nil {
		return fail("setting a parked call's mode", err)
	}
	if _, err := temp.Write(body); err != nil {
		return fail("writing a parked call", err)
	}
	if err := temp.Sync(); err != nil {
		return fail("flushing a parked call", err)
	}
	if err := temp.Close(); err != nil {
		_ = os.Remove(name)
		return fmt.Errorf("closing a parked call: %w", err)
	}
	if err := os.Rename(name, path); err != nil {
		_ = os.Remove(name)
		return fmt.Errorf("publishing a parked call: %w", err)
	}
	if d, err := os.Open(dir); err == nil {
		_ = d.Sync()
		_ = d.Close()
	}
	return nil
}

// ClosePark removes a park and its spent marker, and says whether there was one. The audit log keeps the fact; the file is gone, and a
// closed file is not filed again. Only the owner's routes and the sentinel's clock reach it (server/parks.go).
func ClosePark(id string) bool {
	if !parkIDRE.MatchString(id) {
		return false
	}
	parksMu.Lock()
	defer parksMu.Unlock()
	loadParksLocked()
	_, was := parksByID[id]
	delete(parksByID, id)
	delete(spentParks, id)
	for k := range voidedTaps {
		if strings.HasPrefix(k, id+"/") {
			delete(voidedTaps, k)
		}
	}
	for _, ext := range []string{parkJSONExt, parkSpentExt} {
		if path := parkPath(id, ext); path != "" {
			if err := os.Remove(path); err != nil && !errors.Is(err, fs.ErrNotExist) {
				log.Printf("openassist-gateway: a closed park's file was not removed: %v", err)
			}
		}
	}
	return was
}

// SweepParks closes every park past its lifetime and returns how many went. It runs beside SweepHeld.
func SweepParks() int {
	parksMu.Lock()
	loadParksLocked()
	now := parkClock().UnixMilli()
	var expired []string
	for id, p := range parksByID {
		if !openLocked(p, now) {
			expired = append(expired, id)
		}
	}
	parksMu.Unlock()
	for _, id := range expired {
		ClosePark(id)
	}
	return len(expired)
}

// KindPerform is the Kind the server stamps on a call made under a capability minted to run one parked call. It is the same word as
// capability.KindPerform, which this package may not import (its layer allows neither), so a server test pins the two together.
const KindPerform = "perform"

// isTaskCall reports whether the capability this call arrived under was minted for a task: the principal is stamped from the capability
// and the caller cannot state it.
func isTaskCall(c ToolCall) bool { return strings.HasPrefix(c.Principal, TaskPrincipalPrefix) }

func taskOf(c ToolCall) string { return strings.TrimPrefix(c.Principal, TaskPrincipalPrefix) }

// parkable reports whether this pause may be parked: a plugin tool's, at depth 0, not a private-data pause, and not the pause of a call
// made under a perform capability, which never parks (docs/specs/park-resume.md, "What can park"): a second call of the same fingerprint after the spend is refused, not filed again. The card check and
// the bounds are asked by withParked, after the card is known to show the call.
func parkable(c ToolCall, d Decision) bool {
	return isPluginTool(c.Tool) && c.Depth == 0 && d.Rule != RulePrivateData && c.Kind == ""
}

// withParked is the end of the road for a task's pause on a plugin tool: the owner's lever may refuse it, the bounds may refuse it, and
// otherwise it is parked. A pause withNobodyToAsk let through is a parkable one, so anything that is not parked here is a refusal with the
// pause's own rule id and sentence, as an unattended run's has always been.
func (p *Policy) withParked(d Decision, c ToolCall) Decision {
	if d.Decision != DecisionNeedApproval || !isTaskCall(c) {
		return d
	}
	if p.refuses(AskUnattended) {
		return refusedForNobody(d)
	}
	if why := parkRefusalFor(taskOf(c), c.TraceID, liveFingerprint(c)); why != "" {
		d.Decision = DecisionDeny
		d.Rule = RuleParkRefused
		d.Reason = fmt.Sprintf("%s was paused for a card, but %s. The action does not happen; the run carries on without it and reports what it could not do.", c.Tool, why)
		return d
	}
	// The reason stays the pause's own: it is what the card says. The sentence the model reads is the agent's (core/agent/dispatch.py).
	d.Parked = true
	return d
}

// Fingerprint is what an approval and a perform capability bind: the digest of tool, arguments, namespace and place, recomputed from the call
// in front of the sentinel and never taken from a field the caller sent.
func Fingerprint(c ToolCall) string { return liveFingerprint(c) }

// OpenParkByDigest is the open park of this trace whose fingerprint is this one: what a perform capability confined to the digest is for.
func OpenParkByDigest(trace, fingerprint string) (Park, bool) {
	if fingerprint == "" {
		return Park{}, false
	}
	for _, p := range OpenParks() {
		if p.Trace == trace && p.InputSHA256 == fingerprint {
			return p, true
		}
	}
	return Park{}, false
}

// ParkSpent reports whether the one tap of this park was spent: its marker is on disk, or this process spent it.
func ParkSpent(id string) bool {
	parksMu.Lock()
	defer parksMu.Unlock()
	return parkSpentLocked(id)
}

func parkSpentLocked(id string) bool {
	if spentParks[id] {
		return true
	}
	if path := parkPath(id, parkSpentExt); path != "" {
		if _, err := os.Stat(path); err == nil {
			return true
		}
	}
	return false
}

// spendPark burns the one tap of a park: it writes `<id>.spent`, empty and synced, exclusively, so of any number of presentations one
// spends. A failed write is a failed spend. A tap a settle has voided spends nothing. Single use is keyed on the park and not on the approval
// id, which is a plain integer the agent can steer.
func spendPark(id, approvalID string) error {
	parksMu.Lock()
	defer parksMu.Unlock()
	loadParksLocked()
	if voidedTaps[id+"/"+approvalID] {
		return fmt.Errorf("park %s: tap #%s was taken back by a settle and spends nothing", id, approvalID)
	}
	if parkSpentLocked(id) {
		return fmt.Errorf("park %s is already spent", id)
	}
	if path := parkPath(id, parkSpentExt); path != "" {
		f, err := os.OpenFile(path, os.O_CREATE|os.O_EXCL|os.O_WRONLY, 0o640)
		if err != nil {
			return fmt.Errorf("recording that park %s was spent: %w", id, err)
		}
		if err := f.Sync(); err != nil {
			_ = f.Close()
			_ = os.Remove(path)
			return fmt.Errorf("flushing park %s's spent marker: %w", id, err)
		}
		_ = f.Close()
		if d, err := os.Open(filepath.Dir(path)); err == nil {
			_ = d.Sync()
			_ = d.Close()
		}
	}
	spentParks[id] = true
	return nil
}

// SettlePark takes back the tap approvalID made on this park and says whether the park is spent. After it returns no presentation of that tap
// can spend, so the card may say what it says: a presentation already past its checks that spends first is reported spent here, and one that
// spends later is refused. The tap is voided by park and approval together, so a later tap on the same park, which gets a new approval id,
// works.
func SettlePark(id, approvalID string) (spent bool) {
	parksMu.Lock()
	defer parksMu.Unlock()
	loadParksLocked()
	voidedTaps[id+"/"+approvalID] = true
	return parkSpentLocked(id)
}
