// Package exectoken mints the signed, one-shot permission the runner requires before it
// executes anything the sentinel allowed, and tracks which nonce each one carried so
// /exec/outcome can tell "a nonce this gateway minted" from "a nonce it never heard of".
//
// ASYMMETRIC ON PURPOSE (doctrine rules 1 and 4). The sentinel signs with an Ed25519 PRIVATE
// key the runner never holds; the runner verifies with the PUBLIC half, which is not a
// credential and may sit in plain environment on a container with no network at all. An HMAC
// shared with the runner would put a key in the one place a hijacked shell already runs.
//
// PURE EXCEPT FOR THE CLOCK AND THE RANDOM SOURCE: standard library only, so both halves of
// the gateway (minting here) and the runner (verifying in Python, core/runner/ticket.py) can
// be read as one signed shape without either importing the other.
package exectoken

import (
	"crypto/ed25519"
	"crypto/rand"
	"crypto/sha256"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"strings"
	"sync"
	"time"
)

// Version is the one shape this package mints — 3, with Kind among its claims (2 added
// RunnerBoot). A runner reading an older or newer `v` than it knows refuses rather than
// guesses (see core/runner/ticket.py): a reader built for 2 would silently ignore a claim it
// never knew to check, so the version itself is what makes an old runner refuse a ticket it
// cannot bind rather than run it unbound.
const Version = 3

// A ticket's Kind says what it is permission for. A shell ticket's CommandSHA256 is a hash
// of the model's command text and a plugin ticket's is a hash of a tool, its place and its
// arguments, so one string can hash to both: a shell command spelled as the plugin call's
// fingerprint preimage would otherwise be a ticket for the call. The kind is signed, so
// neither is ever presented as the other (core/runner/ticket.py refuses what is not shell;
// the rooms broker refuses what is not plugin).
const (
	KindShell  = "shell"
	KindPlugin = "plugin"
)

// ExpirySkew is added to the caller's own clamped budget (`v1.Request.Budget()`) when an
// exec ticket's expiry is computed: enough for one HTTP round trip from `/authorize` to the
// runner's socket, never a cover for a command's own long run — the ticket is spent on
// VERIFICATION, not on the command finishing.
const ExpirySkew = 30 * time.Second

// OutcomeWindow is how much LONGER an `Outcomes` entry survives past the ticket's own
// verification expiry, so a report for a long-running command still finds its nonce.
//
// Ten minutes, independent of the ticket's own `Budget() + ExpirySkew`: a command may run
// the policy's `max_bash_seconds` (`core/agent/bash.py` clamps its setting to it) long after the signature itself has stopped
// mattering, and the two windows answer different questions — one is how long this
// signature is worth trusting, the other is how long the gateway waits to hear what the
// command it already allowed went on to do.
const OutcomeWindow = 10 * time.Minute

// OutcomeMargin is added to the policy's `max_bash_seconds` when the window is derived from it.
const OutcomeMargin = 2 * time.Minute

// OutcomeWindowFor is the outcome window for a policy whose longest permitted command is
// maxBashSeconds: that bound plus OutcomeMargin, never shorter than OutcomeWindow. An absent
// key (zero) keeps OutcomeWindow.
func OutcomeWindowFor(maxBashSeconds int) time.Duration {
	derived := time.Duration(maxBashSeconds)*time.Second + OutcomeMargin
	if maxBashSeconds <= 0 || derived < OutcomeWindow {
		return OutcomeWindow
	}
	return derived
}

// Claims is the ticket's signed body, carried on the wire as
// `base64url(json) + "." + base64url(signature)`. Field order here is cosmetic — the
// signature covers the exact bytes `json.Marshal` produces, and the runner verifies those
// same bytes rather than re-encoding the parsed claims, so no side ever needs a canonical
// re-serialization to agree with the other.
type Claims struct {
	V             int    `json:"v"`
	TraceID       string `json:"trace_id"`
	SpanID        string `json:"span_id"`
	Cwd           string `json:"cwd"`
	CommandSHA256 string `json:"command_sha256"`
	IssuedMs      int64  `json:"issued_ms"`
	ExpiresMs     int64  `json:"expires_ms"`
	Nonce         string `json:"nonce"`

	// RunnerBoot names the runner process this ticket is good for — a random id the runner
	// mints at its own start and refuses to see named differently (`core/runner/ticket.py`'s
	// `BOOT_ID`). PUBLIC BY DESIGN, not a credential: this ticket binds TO it rather than
	// being verified WITH it, so there is nothing here for a holder to spend.
	RunnerBoot string `json:"runner_boot"`

	// Kind is KindShell or KindPlugin, on every ticket. Tool is a plugin ticket's wire name
	// (`mcp__<server>__<tool>`) and empty on a shell ticket. A call with no arguments has a
	// fingerprint of its own (tool, place, `{}`), and the tool is a claim as well: whatever the
	// arguments, the ticket is for that tool and no other. For a plugin ticket CommandSHA256
	// is `digest.InputSHA256(Tool, arguments, ns, cwd)`, the fingerprint the approval binds,
	// and RunnerBoot is the room's boot id (the broker's boot plus the room id).
	Kind string `json:"kind"`
	Tool string `json:"tool,omitempty"`

	// Approved says a human tapped THIS EXACT command: the sentinel sets it on a shell ticket only for a call it allowed on an approval it verified
	// (`policy.HumanApproved`), and the runner then runs the command without the read-only lock it puts on every other (core/runner/protocol.py,
	// `run_shell`). It relaxes and never tightens, so a runner that does not read it stays locked and the version does not move; the ticket binds the command's
	// own hash, so the flag is good for that command alone, once.
	Approved bool `json:"approved,omitempty"`

	// Contained are the places a shell command must really land inside the runner's workspace to run at all: the operands of a
	// destroy and the targets of a write that a chat's mode let through as the workspace's own, and the folders a line's moves placed a program
	// that writes where it runs in. The sentinel placed them by following links on its own disk, which is not the runner's, so the runner
	// resolves each on its own (core/runner/protocol.py, `escaping`) and runs nothing when one leaves /workspace. Signed, so whoever carries
	// the ticket cannot drop it. It tightens, and the version stays 3 only because the sentinel and the runner ship from one build: a
	// runner that did not read it would run what the sentinel judged on a disk it could not see.
	Contained []string `json:"contained,omitempty"`
}

// CommandSHA256 is the fingerprint both sides bind: sha256 over the command with its
// surrounding whitespace trimmed. TRIMMED, because `core.agent.bash._bash` strips the
// command before it ever reaches the socket — hashing the model's raw, un-stripped argument
// here would bind a different string than the one the runner actually receives and verifies,
// so every command with incidental leading or trailing whitespace would fail
// fingerprint_mismatch despite being the exact command that ran.
func CommandSHA256(command string) string {
	sum := sha256.Sum256([]byte(strings.TrimSpace(command)))
	return hex.EncodeToString(sum[:])
}

// KeyFromSeedBase64 reads OPENASSIST_EXEC_SIGNING_KEY's value: a base64-encoded 32-byte
// Ed25519 seed, the same shape `deploy/mint-secrets.sh` mints and the shape
// `cryptography.hazmat.primitives.asymmetric.ed25519.Ed25519PrivateKey.from_private_bytes`
// reads on the Python side that derives the matching public key.
func KeyFromSeedBase64(raw string) (ed25519.PrivateKey, error) {
	seed, err := base64.StdEncoding.DecodeString(strings.TrimSpace(raw))
	if err != nil {
		return nil, fmt.Errorf("not valid base64: %w", err)
	}
	if len(seed) != ed25519.SeedSize {
		return nil, fmt.Errorf("a seed is %d bytes, this is %d", ed25519.SeedSize, len(seed))
	}
	return ed25519.NewKeyFromSeed(seed), nil
}

// PublicKeyBase64 is the public half a runner verifies with, in the shape
// OPENASSIST_EXEC_PUBLIC_KEY and /healthz's `exec_public_key` both carry it.
func PublicKeyBase64(key ed25519.PrivateKey) string {
	return base64.StdEncoding.EncodeToString(key.Public().(ed25519.PublicKey))
}

// NewNonce is sixteen random bytes, hex — a lookup key carrying no structure of its own, the
// same shape `gateway/internal/ticket.Mint` already uses for a ticket's id.
func NewNonce() (string, error) {
	raw := make([]byte, 16)
	if _, err := rand.Read(raw); err != nil {
		return "", fmt.Errorf("minting an exec ticket's nonce: %w", err)
	}
	return hex.EncodeToString(raw), nil
}

// Mint signs claims and returns the wire shape, or an error when the claims cannot be
// encoded — which stdlib's own `json.Marshal` on this struct never does, so a caller that
// checks it is defending against a future field, not today's.
func Mint(key ed25519.PrivateKey, c Claims) (string, error) {
	body, err := json.Marshal(c)
	if err != nil {
		return "", fmt.Errorf("encoding exec ticket claims: %w", err)
	}
	sig := ed25519.Sign(key, body)
	return b64url(body) + "." + b64url(sig), nil
}

func b64url(raw []byte) string { return base64.RawURLEncoding.EncodeToString(raw) }

// ErrUnknownNonce, ErrNonceAlreadyReported and ErrTraceSpanMismatch are the three ways
// /exec/outcome refuses a report: a nonce this gateway never minted a ticket for, one whose
// outcome already has its row, or one presented with a trace or span the ticket was not
// minted for. Kept apart because they are different fateful facts: the first is a caller
// presenting a stranger's nonce, the second a caller (or a retry) asking to write the same
// row twice, the third a caller attributing a real nonce's outcome to the wrong call.
var (
	ErrUnknownNonce         = errors.New("no ticket this gateway minted carried that nonce")
	ErrNonceAlreadyReported = errors.New("this nonce's outcome was already recorded")
	ErrTraceSpanMismatch    = errors.New(
		"this nonce was minted for a different trace or span")
)

// outcomeState is one minted ticket's nonce: when it stops mattering, whether its report has
// already been written, and the trace/span it was actually minted for — stored so the audit
// row's attribution is the sentinel's own, never a reporter's unchecked word. Kept past its
// first Consume (never deleted until it expires) so a SECOND report for the same nonce is
// told apart from one this gateway never minted at all.
type outcomeState struct {
	expires         time.Time
	traceID, spanID string
	reported        bool
}

// Outcomes tracks which nonce a minted ticket carried, so /exec/outcome can accept exactly
// one report per ticket this gateway actually signed. IN MEMORY, like
// `gateway/internal/ticket.Tickets`: a restart loses every pending nonce, which fails
// closed — an outcome report for a ticket minted before the restart is refused as unknown,
// never silently accepted.
type Outcomes struct {
	mu    sync.Mutex
	live  map[string]outcomeState
	clock func() time.Time
}

// NewOutcomes returns an empty tracker.
func NewOutcomes() *Outcomes {
	return &Outcomes{live: map[string]outcomeState{}, clock: time.Now}
}

func (o *Outcomes) sweepLocked() {
	now := o.clock()
	for nonce, state := range o.live {
		if now.After(state.expires) {
			delete(o.live, nonce)
		}
	}
}

// Mark records that a ticket carrying nonce was just minted for traceID/spanID, and that
// this gateway will accept its outcome report until `expires` — the caller's own
// `OutcomeWindow`, not the ticket's verification expiry; the two are different questions
// (see `OutcomeWindow`). traceID/spanID are what `Consume` checks a report against, so the
// audit row's attribution is this call's own, never the reporter's word.
func (o *Outcomes) Mark(nonce string, expires time.Time, traceID, spanID string) {
	o.mu.Lock()
	defer o.mu.Unlock()
	o.sweepLocked()
	o.live[nonce] = outcomeState{expires: expires, traceID: traceID, spanID: spanID}
}

// ExpiresAt reports when nonce's outcome window closes, and whether it is tracked at all —
// for a test to confirm `Mark` was given the outcome window and not the ticket's own
// shorter verification expiry, without needing to fast-forward a real clock.
func (o *Outcomes) ExpiresAt(nonce string) (time.Time, bool) {
	o.mu.Lock()
	defer o.mu.Unlock()
	state, ok := o.live[nonce]
	return state.expires, ok
}

// Consume reports the outcome for nonce exactly once, for exactly the trace and span it was
// minted for: nil the first time traceID/spanID match what `Mark` recorded,
// ErrTraceSpanMismatch when they do not, ErrNonceAlreadyReported on every call after a
// successful one while the nonce is still live, ErrUnknownNonce for a nonce this gateway
// never minted (or one that has since expired and aged out of the map).
func (o *Outcomes) Consume(nonce, traceID, spanID string) error {
	o.mu.Lock()
	defer o.mu.Unlock()
	o.sweepLocked()
	state, ok := o.live[nonce]
	if !ok {
		return ErrUnknownNonce
	}
	if state.traceID != traceID || state.spanID != spanID {
		return ErrTraceSpanMismatch
	}
	if state.reported {
		return ErrNonceAlreadyReported
	}
	state.reported = true
	o.live[nonce] = state
	return nil
}

// Release undoes a Consume that did not end in a durably written row — an audit write that
// failed, never a report that actually succeeded — so a caller's legitimate retry is not
// refused `ErrNonceAlreadyReported` for a row that was never written. A nonce that aged out
// of the map between Consume and Release has nothing to release, which is fine: a retry for
// it fails closed as ErrUnknownNonce either way, the same answer an operator reading the log
// would expect for a report this late.
func (o *Outcomes) Release(nonce string) {
	o.mu.Lock()
	defer o.mu.Unlock()
	if state, ok := o.live[nonce]; ok {
		state.reported = false
		o.live[nonce] = state
	}
}
