package audit

import (
	"encoding/json"
	"fmt"
	"log"
	"os"
	"path/filepath"
	"regexp"
	"strings"
	"time"

	"openassist/gateway/internal/digest"
	"openassist/gateway/internal/policy"
)

// The held-call spool: the full action, for the one call a human is about to be shown.
//
// The audit log stays one bounded line per decision, because it is read by reports, folded into
// the database and kept forever. The approval card needs the whole command or email body,
// including the part after byte 240 where the consequence usually lives, and widening
// `input_digest` would put the owner's content permanently into a log deliberately kept free of
// it. So the full action goes to a transient file instead: one per held call in `held/` beside
// the day's log, mode 0640 (the console reads it through the group), which core folds into
// `approval_previews` when it ingests the decision. This process removes it (SweepHeld): the door
// mounts /audit read-only, so core's delete after the fold fails there.
//
// This is the showing, not the gate: the fingerprint that decides whether a resumed call is the
// one approved rides the JSONL as `input_sha256`. So every failure here is soft, and a decision
// never fails to be recorded because its illustration could not be. Redaction is best-effort, as
// for `digest.Of`: it lets the person tapping approve read what they approve, and does not make a
// hostile input safe to display.

// heldRecord is one held call's full action, as core will read it.
type heldRecord struct {
	SpanID   string `json:"span_id"`
	TraceID  string `json:"trace_id"`
	Ns       string `json:"ns"`
	Tool     string `json:"tool"`
	TsMs     int64  `json:"ts_ms"`
	Action   string `json:"action"`
	InputSHA string `json:"input_sha256"`
	// Cwd is where the call would run: the same command line means different things in different
	// directories. The field is the contract; the line WriteHeld appends to Action is what
	// reaches today's card, which shows the spooled action verbatim.
	Cwd string `json:"cwd,omitempty"`
	// Input is the arguments themselves, unredacted, for edit-before-approve: an editor can only
	// be offered over the true values, since redacted text edited and re-issued would execute the
	// redaction marker as an argument. This is a recorded loosening of "tool_input is never
	// logged", on narrow terms: held calls only, a transient file core folds and deletes, and the
	// size bound below. `null` when the input is oversized or unencodable; the card then offers
	// no editor. `{}` for a call with no arguments, which is an input like any other.
	Input map[string]any `json:"input"`
	// PreviewMAC ties `Action` to `InputSHA` and the trace under the approval key, so the door can tell the
	// text this process rendered from text written into the table afterwards
	// (policy.PreviewMAC). Empty where no key is held, and then nothing checks it.
	PreviewMAC string `json:"preview_mac,omitempty"`
	// PrivateMatch, Leaves, Sources and Host are a private-data card's From, To and What-leaves (policy.PrivateExtra): the structured match
	// (class, source, would, masked: never the value), a line per thing that leaves, the labels of what the session read, and the host. The
	// tag covers all four, so a column the room rewrites fails the card at the door. Absent on every other card.
	PrivateMatch *policy.PrivateMatch `json:"private_match,omitempty"`
	Leaves       []string             `json:"leaves,omitempty"`
	Sources      []string             `json:"sources,omitempty"`
	Host         string               `json:"host,omitempty"`
}

// maxSpooledInput bounds the raw arguments the spool will carry. A call whose encoded
// input exceeds this is still held, still shown via its rendering — just not editable.
const maxSpooledInput = 64 * 1024

// safeSpan bounds what may become a filename. The span id arrives from the agent's own stream
// (`toolu_…`), so a value like `../../config/policy.json` would make WriteHeld a way to overwrite
// the rails it protects. Anything but the shape real ids have is refused, not sanitised: a
// rewritten name would silently spool one call's action under another's key.
var safeSpan = regexp.MustCompile(`^[A-Za-z0-9_.:-]{1,128}$`)

// HeldSpoolRetention is how long a spooled action is kept before SweepHeld removes it: twice the
// approval expiry, like `policy.HoldRetention`. Core expires an unanswered card after 24 h
// (`EXPIRE_AFTER_MS` in `core/security/approval_queue.py`) and folds the spool in within seconds
// of the pause, so the second day is margin for a fold delayed by a stopped core.
const HeldSpoolRetention = 48 * time.Hour

// SweepHeld removes spooled actions older than HeldSpoolRetention and returns how many went. Only
// regular `*.json` files directly in `held/` are candidates, never a link, a directory or
// anything outside it. Every failure is logged and skipped: a spool that could not be removed
// costs disk, never a decision.
func (a *Auditor) SweepHeld(now time.Time) int {
	// The parked calls past their lifetime go with it (policy.ParkLifetime): the same sweep, the same places it runs.
	policy.SweepParks()
	dir := a.heldDir()
	entries, err := os.ReadDir(dir)
	if err != nil {
		if !os.IsNotExist(err) {
			log.Printf("openassist-gateway: could not read the held-call spool to sweep it: %v", err)
		}
		return 0
	}
	cutoff := now.Add(-HeldSpoolRetention)
	removed := 0
	for _, entry := range entries {
		if !entry.Type().IsRegular() || filepath.Ext(entry.Name()) != ".json" {
			continue
		}
		info, err := entry.Info()
		if err != nil {
			if !os.IsNotExist(err) {
				log.Printf("openassist-gateway: held spool %s not swept: %v", entry.Name(), err)
			}
			continue
		}
		if !info.ModTime().Before(cutoff) {
			continue
		}
		if err := os.Remove(filepath.Join(dir, entry.Name())); err != nil {
			if !os.IsNotExist(err) {
				log.Printf("openassist-gateway: held spool %s not swept: %v", entry.Name(), err)
			}
			continue
		}
		removed++
	}
	return removed
}

// heldDir is where the spool lives; WriteHeld creates it lazily.
func (a *Auditor) heldDir() string { return filepath.Join(a.dir, "held") }

// renderHeld is the record a held call's spool file holds, or ok=false for a call with nothing to show beyond the tool name. The
// span is a filename here, so one that is not the shape real ids have is an error.
//
// always asks for a record even then (a parked call has to be shown), with the audit line's own reading of the call as its action.
func renderHeld(c policy.ToolCall, d policy.Decision, always bool) (rec heldRecord, ok bool, err error) {
	host := d.Host
	span := c.SpanID
	if span == "" {
		span = c.ToolUseID
	}
	if !safeSpan.MatchString(span) {
		return heldRecord{}, false, fmt.Errorf("gateway: refusing to spool a held call under span id %q", span)
	}
	// The card is drawn from the arguments unless it is the one the policy says is not (policy.CardIsOfArguments, which
	// is also where a call whose arguments the card cannot show is refused before it gets here).
	var action string
	switch {
	case !policy.CardIsOfArguments(c, d):
		query, _ := c.ToolInput["query"].(string)
		action = digest.SearchActionIn(host, query, c.Cwd)
	default:
		action = digest.ActionLeadingIn(c.Tool, c.ToolInput, d.CardLead, c.Cwd)
	}
	if action == "" && always {
		action = shownOf(c, d)
	}
	if action == "" {
		// Nothing to show beyond the tool name, which the approval row already carries.
		return heldRecord{}, false, nil
	}
	rec = heldRecord{
		SpanID:   span,
		TraceID:  c.TraceID,
		Ns:       c.Ns,
		Tool:     c.Tool,
		TsMs:     time.Now().UnixMilli(),
		Action:   action,
		InputSHA: digest.InputSHA256(c.Tool, c.ToolInput, callContext(c)),
		Cwd:      c.Cwd,
	}
	if encoded, encErr := json.Marshal(c.ToolInput); encErr == nil && len(encoded) <= maxSpooledInput {
		rec.Input = c.ToolInput
		if rec.Input == nil {
			// A call with no arguments is `{}`, which the card fingerprints; `null` is the input the spool could not carry.
			rec.Input = map[string]any{}
		}
	}
	extra := policy.PrivateExtra(c, d)
	rec.PrivateMatch, rec.Leaves, rec.Sources, rec.Host = extra.Match, extra.Leaves, extra.Sources, extra.Host
	rec.PreviewMAC = policy.PreviewMAC(c.TraceID, span, c.Tool, action, rec.InputSHA, extra)
	return rec, true, nil
}

// Shown is the record WriteHeld would spool for this call under this decision, as JSON, or nil when the call shows nothing beyond its
// tool name (or its span is not the shape real ids have). A mode's card is drawn from it (server/verdict.go), so an Ask chat's card is
// the very card the same call gets when this gateway holds it: one rendering, one tag (policy.PreviewMAC).
func Shown(c policy.ToolCall, d policy.Decision) json.RawMessage {
	rec, ok, err := renderHeld(c, d, false)
	if err != nil || !ok {
		return nil
	}
	body, err := json.Marshal(rec)
	if err != nil {
		return nil
	}
	return body
}

// WriteHeld spools the full action for one held call. It returns an error for the caller to log;
// that error is never a reason to fail the decision. The decision's host is what a search's card
// names because its arguments cannot. Its CardLead is the arguments the card opens with.
func (a *Auditor) WriteHeld(c policy.ToolCall, d policy.Decision) error {
	rec, ok, err := renderHeld(c, d, false)
	if err != nil || !ok {
		return err
	}
	span := rec.SpanID
	dir := a.heldDir()
	if err := os.MkdirAll(dir, 0o750); err != nil {
		return fmt.Errorf("gateway: creating held dir %q: %w", dir, err)
	}
	body, err := json.Marshal(rec)
	if err != nil {
		return fmt.Errorf("gateway: marshaling held call: %w", err)
	}

	// Written through a temp file in the same directory and renamed, so a reader arriving
	// mid-write finds nothing or the whole record. Core polls this directory on its own schedule,
	// and a half-written object it skips would be a card that renders a digest for no visible
	// reason.
	temp, err := os.CreateTemp(dir, ".held-*")
	if err != nil {
		return fmt.Errorf("gateway: creating held temp file: %w", err)
	}
	name := temp.Name()
	if err := temp.Chmod(0o640); err != nil {
		_ = temp.Close()
		_ = os.Remove(name)
		return fmt.Errorf("gateway: chmod on held temp file: %w", err)
	}
	if _, err := temp.Write(body); err != nil {
		_ = temp.Close()
		_ = os.Remove(name)
		return fmt.Errorf("gateway: writing held call: %w", err)
	}
	if err := temp.Close(); err != nil {
		_ = os.Remove(name)
		return fmt.Errorf("gateway: closing held call: %w", err)
	}
	final := filepath.Join(dir, span+".json")
	if err := os.Rename(name, final); err != nil {
		_ = os.Remove(name)
		return fmt.Errorf("gateway: publishing held call %q: %w", final, err)
	}
	// The sweep runs here, where the spool grows: one directory read per pause.
	a.SweepHeld(time.Now())
	return nil
}

// fileParked writes the sentinel's record of a call it parked (policy.FilePark) and says its id. The park carries the same rendering the
// spool does, tied to the digest by the same tag, plus what the run had read. An error is a call refused as unrecorded: nothing was
// parked, and the run is told so.
func (a *Auditor) fileParked(c policy.ToolCall, d policy.Decision) (string, error) {
	rec, _, err := renderHeld(c, d, true)
	if err != nil {
		return "", err
	}
	sources, memory, internet := policy.ParkSources(c.TraceID)
	parked, err := policy.FilePark(policy.Park{
		Task: strings.TrimPrefix(c.Principal, policy.TaskPrincipalPrefix), Trace: c.TraceID, Span: rec.SpanID, Ns: c.Ns,
		Tool: c.Tool, Cwd: c.Cwd, InputSHA256: rec.InputSHA, Rule: d.Rule, Reason: d.Reason, Action: rec.Action,
		PreviewMAC: rec.PreviewMAC, Input: rec.Input, Sources: sources, ReadMemory: memory, ReadInternet: internet,
	})
	if err != nil {
		return "", fmt.Errorf("gateway: a call that cannot be parked is refused as unrecorded: %w", err)
	}
	return parked.ID, nil
}
