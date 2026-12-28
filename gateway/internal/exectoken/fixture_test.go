package exectoken

import (
	"crypto/ed25519"
	"encoding/base64"
	"encoding/json"
	"os"
	"path/filepath"
	"testing"
)

// THE LOCKSTEP FIXTURE, GENERATED HERE AND PINNED FOREVER AFTER — the
// `gateway/testdata/decision-mac.json` pattern, for a signature rather than an HMAC. A fixed
// seed makes Ed25519 signing fully reproducible (no randomness rides along the way key
// GENERATION would carry some), so this test recomputes the same tickets
// `gateway/testdata/exec-ticket.json` carries and fails if either side drifts from the other:
// a change to Mint's signed bytes turns this test red, and a hand-edit of the fixture turns
// it red the other way.
var fixtureSeed = func() []byte {
	seed := make([]byte, ed25519.SeedSize)
	for i := range seed {
		seed[i] = byte(i + 1)
	}
	return seed
}()

type execTicketFixture struct {
	SeedBase64      string `json:"seed_base64"`
	PublicKeyBase64 string `json:"public_key_base64"`
	Command         string `json:"command"`
	Cwd             string `json:"cwd"`
	TraceID         string `json:"trace_id"`
	SpanID          string `json:"span_id"`
	RunnerBoot      string `json:"runner_boot"`
	ValidTicket     string `json:"valid_ticket"`
	TamperedTicket  string `json:"tampered_ticket"`
	ExpiredTicket   string `json:"expired_ticket"`
	PluginTicket    string `json:"plugin_ticket"`
	ApprovedTicket  string `json:"approved_ticket"`
	ContainedTicket string `json:"contained_ticket"`
}

func loadExecTicketFixture(t *testing.T) execTicketFixture {
	t.Helper()
	body, err := os.ReadFile(filepath.Join("..", "..", "testdata", "exec-ticket.json"))
	if err != nil {
		t.Fatalf("reading the shared fixture: %v", err)
	}
	var fixture execTicketFixture
	if err := json.Unmarshal(body, &fixture); err != nil {
		t.Fatalf("parsing the shared fixture: %v", err)
	}
	return fixture
}

func TestTheExecTicketFixtureIsReproducedByMint(t *testing.T) {
	fixture := loadExecTicketFixture(t)
	key := ed25519.NewKeyFromSeed(fixtureSeed)

	if fixture.SeedBase64 != base64.StdEncoding.EncodeToString(fixtureSeed) {
		t.Fatal("the fixture's own seed does not match the seed this test signs with")
	}
	if fixture.PublicKeyBase64 != PublicKeyBase64(key) {
		t.Fatal("the fixture's public key does not match the seed's own derived public half")
	}

	// FAR IN THE FUTURE (2100-01-01T00:00:00Z) so this fixture stays "valid" for as long as
	// this repository exists, rather than drifting into "expired" the way a near-term
	// timestamp eventually would.
	const farFutureMs = 4102444800000
	claims := Claims{V: Version, TraceID: fixture.TraceID, SpanID: fixture.SpanID,
		Cwd: fixture.Cwd, CommandSHA256: CommandSHA256(fixture.Command),
		IssuedMs: 1700000000000, ExpiresMs: farFutureMs, Nonce: "fixture-nonce-valid",
		RunnerBoot: fixture.RunnerBoot, Kind: KindShell}
	valid, err := Mint(key, claims)
	if err != nil {
		t.Fatalf("minting the valid ticket: %v", err)
	}
	if valid != fixture.ValidTicket {
		t.Errorf("the valid ticket drifted from the committed fixture.\nrecomputed: %s\n"+
			"committed:  %s\nIf Mint's signed bytes changed on purpose, regenerate the "+
			"fixture — which turns the Python suite red until core/runner/ticket changes "+
			"too.", valid, fixture.ValidTicket)
	}

	expired := claims
	expired.Nonce = "fixture-nonce-expired"
	expired.IssuedMs, expired.ExpiresMs = 1, 2
	expiredTicket, err := Mint(key, expired)
	if err != nil {
		t.Fatalf("minting the expired ticket: %v", err)
	}
	if expiredTicket != fixture.ExpiredTicket {
		t.Errorf("the expired ticket drifted from the committed fixture.\nrecomputed: %s\n"+
			"committed:  %s", expiredTicket, fixture.ExpiredTicket)
	}

	// THE PLUGIN TICKET IS THE VALID ONE'S CLAIMS WITH ONLY ITS KIND, TOOL AND NONCE CHANGED, so the Python suite's refusal of
	// it (wrong_kind) is the kind and nothing else: the command, cwd, trace, boot and expiry would all have passed.
	plugin := claims
	plugin.Kind, plugin.Tool, plugin.Nonce = KindPlugin, "mcp__gmail-mcp__list_accounts", "fixture-nonce-plugin"
	pluginTicket, err := Mint(key, plugin)
	if err != nil {
		t.Fatalf("minting the plugin ticket: %v", err)
	}
	if pluginTicket != fixture.PluginTicket {
		t.Errorf("the plugin ticket drifted from the committed fixture.\nrecomputed: %s\n"+
			"committed:  %s", pluginTicket, fixture.PluginTicket)
	}

	// THE APPROVED TICKET IS THE VALID ONE'S CLAIMS WITH ONLY THE NONCE AND `approved` CHANGED, so the Python suite reading it as a human's yes is the flag and
	// nothing else; and the valid ticket, which has no `approved` in its signed bytes at all, still reads as nobody's.
	approved := claims
	approved.Nonce, approved.Approved = "fixture-nonce-approved", true
	approvedTicket, err := Mint(key, approved)
	if err != nil {
		t.Fatalf("minting the approved ticket: %v", err)
	}
	if approvedTicket != fixture.ApprovedTicket {
		t.Errorf("the approved ticket drifted from the committed fixture.\nrecomputed: %s\n"+
			"committed:  %s", approvedTicket, fixture.ApprovedTicket)
	}

	// THE CONTAINED TICKET IS THE VALID ONE'S CLAIMS WITH ONLY THE NONCE AND `contained` CHANGED, so the Python suite reading the place to
	// check is the claim and nothing else.
	contained := claims
	contained.Nonce, contained.Contained = "fixture-nonce-contained", []string{fixture.Cwd + "/link"}
	containedTicket, err := Mint(key, contained)
	if err != nil {
		t.Fatalf("minting the contained ticket: %v", err)
	}
	if containedTicket != fixture.ContainedTicket {
		t.Errorf("the contained ticket drifted from the committed fixture.\nrecomputed: %s\n"+
			"committed:  %s", containedTicket, fixture.ContainedTicket)
	}

	// THE TAMPERED TICKET IS THE VALID ONE'S OWN CLAIMS, signature-corrupted — generated
	// the same way `exec_test.go`'s sibling pin corrupts one, so this test demonstrates it
	// is not pinning a ticket that happens to look different for some other reason.
	if !ed25519.Verify(key.Public().(ed25519.PublicKey), bodyOf(t, fixture.ValidTicket),
		sigOf(t, fixture.ValidTicket)) {
		t.Fatal("the committed valid ticket does not verify with its own public key")
	}
	if ed25519.Verify(key.Public().(ed25519.PublicKey), bodyOf(t, fixture.TamperedTicket),
		sigOf(t, fixture.TamperedTicket)) {
		t.Fatal("the committed tampered ticket verifies — it is not actually tampered")
	}
}

func bodyOf(t *testing.T, ticket string) []byte {
	t.Helper()
	parts := splitTicket(t, ticket)
	body, err := base64.RawURLEncoding.DecodeString(parts[0])
	if err != nil {
		t.Fatalf("decoding the ticket body: %v", err)
	}
	return body
}

func sigOf(t *testing.T, ticket string) []byte {
	t.Helper()
	parts := splitTicket(t, ticket)
	sig, err := base64.RawURLEncoding.DecodeString(parts[1])
	if err != nil {
		t.Fatalf("decoding the ticket signature: %v", err)
	}
	return sig
}

func splitTicket(t *testing.T, ticket string) [2]string {
	t.Helper()
	for i := range ticket {
		if ticket[i] == '.' {
			return [2]string{ticket[:i], ticket[i+1:]}
		}
	}
	t.Fatalf("not a body.signature ticket: %q", ticket)
	return [2]string{}
}
