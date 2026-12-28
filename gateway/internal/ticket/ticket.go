// Package ticket is the one-shot permission for a call this gateway DECIDES and does not
// PERFORM.
//
// Its own package because it is neither a rule nor an execution: a room's secrets live in the
// one process that holds them — deliberately not this one, which forks shells — so the gateway
// decides, another process performs, and this is what makes the decision a PRECONDITION of the
// performing rather than a message the performer is trusted to have read.
package ticket

import (
	"bytes"
	"crypto/rand"
	"crypto/sha256"
	"crypto/subtle"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"sync"
	"time"
)

// Tickets are one-shot permissions to make one call, for the calls this gateway decides and
// does not perform.
//
// THE CASE THIS EXISTS FOR IS A CALL THE GATEWAY CANNOT MAKE ITSELF. A room start opens
// secrets that live in the one process that holds them — deliberately not this one, which
// forks shells. So the gateway decides and another process performs, and the ticket is what
// makes the decision a PRECONDITION of the performing rather than a message the performer is
// trusted to have read.
//
// What it buys, exactly: the untrusted side cannot reach the credential holder without a
// decision from here, because the credential holder redeems the ticket before it reads the
// token. What it does not buy — and no ticket could — is enforcement against the credential
// holder itself. That process can always make its own calls; the point is that the process
// which cannot is the one asking.
//
// BOUND, NOT BEARER. A ticket carries a hash of what it is for, and redeeming it means
// presenting the same call again. An interception buys the right to make the one call that
// was already authorised, within thirty seconds.
//
// IN MEMORY ON PURPOSE. A restart loses every live ticket, which fails closed: the caller
// asks again and gets a fresh decision. Writing them down would make a thirty-second
// permission outlive the process that granted it, for no gain — the approval ledger is on
// disk because forgetting a burned tap REFUNDS it, and forgetting a ticket refunds nothing.
type Tickets struct {
	mu    sync.Mutex
	live  map[string]ticket
	clock func() time.Time
}

type ticket struct {
	binding string
	expires time.Time
}

// TicketTTL is how long a minted ticket is good for.
//
// Long enough for the caller to hand it on and the far side to redeem it; short enough that
// one left in a log or a crash dump is worthless before anyone reads it. It is not a session.
const TicketTTL = 30 * time.Second

var (
	// ErrNoSuchTicket covers every failure to redeem, deliberately. A caller learns that
	// this call is not authorised and learns nothing about which of the four reasons it was
	// — expired, already spent, never minted, or minted for a different call.
	ErrNoSuchTicket = errors.New("no live ticket authorises this call")
	// ErrTicketNotBound is returned when the presented call does not match what was minted.
	// Separate from the above because it is worth SAYING: it means two components disagree
	// about what was authorised, which is a defect rather than an attack.
	ErrTicketNotBound = errors.New("the call presented is not the call this ticket was minted for")
)

// NewTickets returns an empty store.
func NewTickets() *Tickets {
	return &Tickets{live: map[string]ticket{}, clock: time.Now}
}

// NewTicketsWithClock is NewTickets reading time from clock: a test that must put a ticket on either side of
// its lifetime moves a clock it owns rather than sleeping past a deadline on a loaded machine.
func NewTicketsWithClock(clock func() time.Time) *Tickets {
	return &Tickets{live: map[string]ticket{}, clock: clock}
}

// Binding is what a ticket is FOR: the slug, the verb, the path and the body's digest, hashed.
//
// Hashed rather than carried in the clear so the ticket itself discloses nothing about what
// it was minted for. The separator is a byte
// that cannot occur in any of the four, so ("a", "b", "c") and ("ab", "", "c") are
// different bindings rather than the same string. The hash opens with its domain, so no
// connector binding can equal a RoomStartBinding whatever the slug, verb and path say.
// A read carries no body and binds "" (BodySHA256(nil)); a write binds its body, so a ticket
// minted for one entity is worth nothing for another at the same path.
func Binding(slug, method, path, bodySHA256 string) string {
	sum := sha256.Sum256([]byte("connector\x00" + slug + "\x00" + method + "\x00" + path + "\x00" + bodySHA256))
	return hex.EncodeToString(sum[:])
}

// BodySHA256 is the hex digest of a call's body in its canonical JSON: keys sorted, no spaces,
// no HTML escaping — what Python's json.dumps(body, sort_keys=True, separators=(",", ":"),
// ensure_ascii=False) writes for the same decoded value. TRAP: a whole float is "20" here and
// "20.0" there, so the side presenting it digests the value it decoded, not one it rebuilt.
// Nil (no body) is "".
func BodySHA256(body any) (string, error) {
	if body == nil {
		return "", nil
	}
	var out bytes.Buffer
	encoder := json.NewEncoder(&out)
	encoder.SetEscapeHTML(false)
	if err := encoder.Encode(body); err != nil {
		return "", fmt.Errorf("digesting a call's body: %w", err)
	}
	sum := sha256.Sum256(bytes.TrimSuffix(out.Bytes(), []byte("\n")))
	return hex.EncodeToString(sum[:]), nil
}

// Mint issues a ticket for one call. The id is random and carries no structure: it is a
// lookup key, and a key that encoded the call would disclose it.
func (t *Tickets) Mint(binding string) (string, error) { return t.MintFor(binding, TicketTTL) }

// MintFor is Mint with a lifetime of the caller's choosing, which must be positive. A room start's
// ticket is spent within the start, so its lifetime is RoomStartTTL.
func (t *Tickets) MintFor(binding string, ttl time.Duration) (string, error) {
	if ttl <= 0 {
		return "", fmt.Errorf("minting a ticket: a lifetime of %v is not positive", ttl)
	}
	raw := make([]byte, 16)
	if _, err := rand.Read(raw); err != nil {
		return "", fmt.Errorf("minting a ticket: %w", err)
	}
	id := hex.EncodeToString(raw)

	t.mu.Lock()
	defer t.mu.Unlock()
	t.sweepLocked()
	t.live[id] = ticket{binding: binding, expires: t.clock().Add(ttl)}
	return id, nil
}

// Redeem spends a ticket for exactly the call it was minted for, and never a second time.
//
// The comparison is constant time. An attacker who can ask repeatedly and time the answer
// would otherwise learn a live id one byte at a time, and this is the only check standing
// between the untrusted side and a credentialled call.
func (t *Tickets) Redeem(id, binding string) error {
	t.mu.Lock()
	defer t.mu.Unlock()
	t.sweepLocked()

	found, ok := t.live[id]
	if !ok {
		return ErrNoSuchTicket
	}
	// Burned whatever the binding says. A ticket presented for the wrong call has been
	// handled by something that does not know what it is for, and giving it a second
	// attempt is giving an oracle a second question.
	delete(t.live, id)

	if subtle.ConstantTimeCompare([]byte(found.binding), []byte(binding)) != 1 {
		return ErrTicketNotBound
	}
	return nil
}

// Live is how many tickets are outstanding, for /healthz and for tests.
func (t *Tickets) Live() int {
	t.mu.Lock()
	defer t.mu.Unlock()
	t.sweepLocked()
	return len(t.live)
}

// sweepLocked drops expired tickets. Caller holds t.mu.
//
// On every operation rather than on a timer: the store is small, the work is proportional to
// what is in it, and a background goroutine would be a second thing to shut down correctly.
func (t *Tickets) sweepLocked() {
	now := t.clock()
	for id, found := range t.live {
		if !now.Before(found.expires) {
			delete(t.live, id)
		}
	}
}
