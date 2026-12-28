package exectoken

import (
	"crypto/ed25519"
	"encoding/base64"
	"strings"
	"testing"
	"time"
)

func testKey(t *testing.T) ed25519.PrivateKey {
	t.Helper()
	_, key, err := ed25519.GenerateKey(nil)
	if err != nil {
		t.Fatalf("generating a test key: %v", err)
	}
	return key
}

func TestMintProducesADotSeparatedTicketTheSamePublicKeyVerifies(t *testing.T) {
	key := testKey(t)
	claims := Claims{V: Version, TraceID: "t1", SpanID: "s1", Cwd: "/workspace",
		CommandSHA256: CommandSHA256("echo hi"), IssuedMs: 1000, ExpiresMs: 61000,
		Nonce: "n1"}
	ticket, err := Mint(key, claims)
	if err != nil {
		t.Fatalf("minting: %v", err)
	}
	parts := strings.SplitN(ticket, ".", 2)
	if len(parts) != 2 {
		t.Fatalf("the wire shape is body.signature; got %q", ticket)
	}
	body, err := base64.RawURLEncoding.DecodeString(parts[0])
	if err != nil {
		t.Fatalf("the body is not base64url: %v", err)
	}
	sig, err := base64.RawURLEncoding.DecodeString(parts[1])
	if err != nil {
		t.Fatalf("the signature is not base64url: %v", err)
	}
	if !ed25519.Verify(key.Public().(ed25519.PublicKey), body, sig) {
		t.Fatal("the public half of the signing key does not verify the ticket it signed")
	}
}

func TestATamperedTicketDoesNotVerify(t *testing.T) {
	key := testKey(t)
	ticket, err := Mint(key, Claims{V: Version, Cwd: "/workspace",
		CommandSHA256: CommandSHA256("echo hi"), Nonce: "n1"})
	if err != nil {
		t.Fatalf("minting: %v", err)
	}
	parts := strings.SplitN(ticket, ".", 2)
	body, _ := base64.RawURLEncoding.DecodeString(parts[0])
	sig, _ := base64.RawURLEncoding.DecodeString(parts[1])
	tampered := append([]byte(nil), body...)
	tampered[len(tampered)-1] ^= 0xFF
	if ed25519.Verify(key.Public().(ed25519.PublicKey), tampered, sig) {
		t.Fatal("a one-byte tamper to the signed body still verified")
	}
}

func TestCommandSHA256TrimsWhitespaceBeforeHashing(t *testing.T) {
	plain := CommandSHA256("echo hi")
	padded := CommandSHA256("  echo hi\n")
	if plain != padded {
		t.Fatalf("a command padded with whitespace hashed differently: %s vs %s", plain, padded)
	}
	if plain == CommandSHA256("echo bye") {
		t.Fatal("two different commands hashed the same")
	}
}

func TestKeyFromSeedBase64RoundTripsAndRefusesTheWrongShape(t *testing.T) {
	key := testKey(t)
	seed := key.Seed()
	parsed, err := KeyFromSeedBase64(base64.StdEncoding.EncodeToString(seed))
	if err != nil {
		t.Fatalf("parsing a genuine seed: %v", err)
	}
	if PublicKeyBase64(parsed) != PublicKeyBase64(key) {
		t.Fatal("the parsed key's public half does not match the original")
	}
	for _, bad := range []string{"", "not-base64!!!", base64.StdEncoding.EncodeToString([]byte("short"))} {
		if _, err := KeyFromSeedBase64(bad); err == nil {
			t.Errorf("%q was accepted as a signing key seed", bad)
		}
	}
}

func TestOutcomesAcceptsOneConsumePerMintedNonce(t *testing.T) {
	o := NewOutcomes()
	if err := o.Consume("never-minted", "t1", "s1"); err != ErrUnknownNonce {
		t.Fatalf("a nonce never minted answered %v, want ErrUnknownNonce", err)
	}
	o.Mark("n1", time.Now().Add(time.Minute), "t1", "s1")
	if err := o.Consume("n1", "t1", "s1"); err != nil {
		t.Fatalf("the first consume of a minted nonce failed: %v", err)
	}
	if err := o.Consume("n1", "t1", "s1"); err != ErrNonceAlreadyReported {
		t.Fatalf("a second consume answered %v, want ErrNonceAlreadyReported", err)
	}
}

func TestOutcomesRefusesAReportNamingADifferentTraceOrSpan(t *testing.T) {
	o := NewOutcomes()
	o.Mark("n1", time.Now().Add(time.Minute), "t1", "s1")
	if err := o.Consume("n1", "t1", "s-wrong"); err != ErrTraceSpanMismatch {
		t.Fatalf("a report naming a different span answered %v, want ErrTraceSpanMismatch", err)
	}
	if err := o.Consume("n1", "t-wrong", "s1"); err != ErrTraceSpanMismatch {
		t.Fatalf("a report naming a different trace answered %v, want ErrTraceSpanMismatch", err)
	}
	// THE PASSING TWIN: the genuine trace and span still consume the nonce, so the two
	// refusals above are the mismatch being checked, not the nonce being unusable at all.
	if err := o.Consume("n1", "t1", "s1"); err != nil {
		t.Fatalf("the genuine trace and span were refused: %v", err)
	}
}

func TestOutcomesForgetsAnExpiredNonce(t *testing.T) {
	now := time.Now()
	o := &Outcomes{live: map[string]outcomeState{}, clock: func() time.Time { return now }}
	o.Mark("n1", now.Add(-time.Second), "t1", "s1") // already expired the moment it is marked
	if err := o.Consume("n1", "t1", "s1"); err != ErrUnknownNonce {
		t.Fatalf("an expired nonce answered %v, want ErrUnknownNonce", err)
	}
}
