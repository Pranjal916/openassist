package ticket

import (
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"strings"
	"sync"
	"testing"
	"time"
)

func tickets(t *testing.T) (*Tickets, func(time.Duration)) {
	t.Helper()
	now := time.Unix(1_700_000_000, 0)
	store := NewTickets()
	store.clock = func() time.Time { return now }
	return store, func(d time.Duration) { now = now.Add(d) }
}

// A TICKET IS SPENT ONCE.
//
// The whole mechanism. Two reads of a mailbox are two decisions, and a permission that can
// be presented twice is a standing one wearing a short expiry.
func TestATicketIsSpentOnce(t *testing.T) {
	store, _ := tickets(t)
	binding := Binding("gmail", "GET", "/gmail/v1/users/me/messages", "")

	id, err := store.Mint(binding)
	if err != nil {
		t.Fatalf("minting: %v", err)
	}
	if err := store.Redeem(id, binding); err != nil {
		t.Fatalf("the first redemption failed: %v", err)
	}
	if err := store.Redeem(id, binding); !errors.Is(err, ErrNoSuchTicket) {
		t.Errorf("the second redemption gave %v; one decision authorised one call", err)
	}
	if store.Live() != 0 {
		t.Errorf("%d tickets outstanding after the only one was spent", store.Live())
	}
}

// A TICKET IS BOUND TO THE CALL IT WAS MINTED FOR.
//
// Without the binding it is a bearer token for anything the credential holder will sign: ask
// for a decision about one message, present the ticket for the whole mailbox. The three
// parts are separate because changing any one of them is a different call.
func TestATicketIsBoundToTheCallItWasMintedFor(t *testing.T) {
	store, _ := tickets(t)
	const (
		slug   = "gmail"
		method = "GET"
		path   = "/gmail/v1/users/me/messages/18f2"
	)

	for _, tc := range []struct {
		name                        string
		slug, method, presentedPath string
	}{
		{"a different connector", "gcalendar", method, path},
		{"a different verb", slug, "POST", path},
		{"a different path", slug, method, "/gmail/v1/users/me/messages"},
		{"the whole mailbox instead of one message", slug, method, "/gmail/v1/users/me/messages?maxResults=500"},
	} {
		t.Run(tc.name, func(t *testing.T) {
			id, err := store.Mint(Binding(slug, method, path, ""))
			if err != nil {
				t.Fatalf("minting: %v", err)
			}
			err = store.Redeem(id, Binding(tc.slug, tc.method, tc.presentedPath, ""))
			if !errors.Is(err, ErrTicketNotBound) {
				t.Errorf("a ticket for %q was redeemed for %q/%q/%q: %v",
					path, tc.slug, tc.method, tc.presentedPath, err)
			}
			// And it is gone: something presented it for a call it was not for, which is
			// either a defect or a probe, and both get one attempt.
			if err := store.Redeem(id, Binding(slug, method, path, "")); !errors.Is(err, ErrNoSuchTicket) {
				t.Errorf("a misused ticket survived to be used correctly: %v", err)
			}
		})
	}
}

// A TICKET EXPIRES, AND THE EXPIRY IS NOT A LIVENESS CHECK ON THE CALLER.
//
// Thirty seconds is long enough to hand it on and short enough that one left in a log is
// worthless before anyone reads it.
func TestATicketExpires(t *testing.T) {
	store, advance := tickets(t)
	binding := Binding("gmail", "GET", "/gmail/v1/users/me/profile", "")

	id, err := store.Mint(binding)
	if err != nil {
		t.Fatalf("minting: %v", err)
	}
	advance(TicketTTL - time.Second)
	if store.Live() != 1 {
		t.Fatal("a ticket expired before its time")
	}
	advance(2 * time.Second)
	if err := store.Redeem(id, binding); !errors.Is(err, ErrNoSuchTicket) {
		t.Errorf("an expired ticket was redeemed: %v", err)
	}
	if store.Live() != 0 {
		t.Errorf("%d expired tickets are still held", store.Live())
	}
}

// A TICKET THIS GATEWAY NEVER MINTED IS NOT ACCEPTED, and the refusal says the same thing
// for every reason it could have.
//
// A caller learning WHICH of expired, spent, unknown or wrong-call applies is a caller being
// told whether an id it guessed was ever real.
func TestAnInventedTicketIsRefused(t *testing.T) {
	store, _ := tickets(t)
	binding := Binding("gmail", "GET", "/gmail/v1/users/me/profile", "")

	for _, id := range []string{"", "0", strings.Repeat("a", 32), strings.Repeat("f", 64)} {
		if err := store.Redeem(id, binding); !errors.Is(err, ErrNoSuchTicket) {
			t.Errorf("redeeming an invented id %q gave %v", id, err)
		}
	}
}

// TWO ATTEMPTS AT ONCE ARE ONE SPEND.
//
// A retry racing its own original is the ordinary shape of a dropped connection, and the
// store is reached from every request goroutine. Run under -race.
func TestTwoAttemptsAtOnceAreOneSpend(t *testing.T) {
	store := NewTickets()
	binding := Binding("gmail", "GET", "/gmail/v1/users/me/profile", "")
	id, err := store.Mint(binding)
	if err != nil {
		t.Fatalf("minting: %v", err)
	}

	const racers = 16
	var wg sync.WaitGroup
	results := make([]error, racers)
	start := make(chan struct{})
	for i := range racers {
		wg.Add(1)
		go func() {
			defer wg.Done()
			<-start
			results[i] = store.Redeem(id, binding)
		}()
	}
	close(start)
	wg.Wait()

	spent := 0
	for _, err := range results {
		if err == nil {
			spent++
		}
	}
	if spent != 1 {
		t.Errorf("%d of %d racers spent the same ticket", spent, racers)
	}
}

// THE ID DISCLOSES NOTHING ABOUT THE CALL.
//
// It is a lookup key. An id that encoded the connector and the path would put a mailbox
// name in every log line that carries it, and the binding is hashed for the same reason.
func TestATicketIdDisclosesNothingAboutTheCall(t *testing.T) {
	store, _ := tickets(t)
	id, err := store.Mint(Binding("gmail", "GET", "/gmail/v1/users/me/messages/18f2", ""))
	if err != nil {
		t.Fatalf("minting: %v", err)
	}
	for _, leaked := range []string{"gmail", "GET", "messages", "18f2"} {
		if strings.Contains(id, leaked) {
			t.Errorf("the ticket id %q carries %q", id, leaked)
		}
	}
	if len(id) != 32 {
		t.Errorf("the id is %d characters; 16 random bytes is the intended size", len(id))
	}

	// And two mints for the same call are different tickets, or one is a replay of the other.
	other, _ := store.Mint(Binding("gmail", "GET", "/gmail/v1/users/me/messages/18f2", ""))
	if other == id {
		t.Error("two mints produced the same id")
	}
}

// A WRITE'S TICKET IS BOUND TO ITS BODY. The same slug, verb and path with another body — the
// lunch event's ticket presented for the dinner — is refused and the ticket is burned; the
// control is that the body it was minted for redeems.
func TestATicketMintedForOneBodyIsRefusedForAnother(t *testing.T) {
	store, _ := tickets(t)
	first, _ := BodySHA256(map[string]any{"summary": "lunch"})
	second, _ := BodySHA256(map[string]any{"summary": "dinner"})
	path := "/calendar/v3/calendars/primary/events"
	if first == second || first == "" {
		t.Fatalf("two bodies digest alike (%q, %q)", first, second)
	}
	id, _ := store.Mint(Binding("gcalendar", "POST", path, first))
	if err := store.Redeem(id, Binding("gcalendar", "POST", path, second)); !errors.Is(err, ErrTicketNotBound) {
		t.Errorf("a ticket for one body redeemed for another: %v", err)
	}
	id, _ = store.Mint(Binding("gcalendar", "POST", path, first))
	if err := store.Redeem(id, Binding("gcalendar", "POST", path, first)); err != nil {
		t.Errorf("control: the body the ticket was minted for was refused: %v", err)
	}
	if got, _ := BodySHA256(map[string]any{"b": 1, "a": "<&>"}); got != sha(`{"a":"<&>","b":1}`) {
		t.Errorf("the digest is not over sorted, compact, unescaped JSON: %s", got)
	}
}

func sha(s string) string { sum := sha256.Sum256([]byte(s)); return hex.EncodeToString(sum[:]) }
