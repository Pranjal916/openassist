// Package provenance mints and verifies receipts: the sentinel's word that a span of text sits where it sits because the owner, a child
// task or the system put it there. A receipt is a keyed MAC over the span and the place it occupies, so it cannot be lifted onto another
// message and does not survive an edit of the text.
//
// ORIGIN LIVES OUT OF BAND. A receipt is stored beside a row or a block, never rendered into a prompt, so the model can neither read nor
// forge one, and no rule depends on a mark the model could copy. UNSIGNED MEANS OUTSIDE: a label only needs a signature when it raises
// trust, so only `system`, `owner` and `child` carry receipts, and a span with none is outside text. A child's receipt names who spoke
// (the trace the sentinel minted at /turns/child), never that its words are trustworthy.
//
// The key is derived from OPENASSIST_APPROVAL_KEY the way the private marks derive theirs (policy/private_marks.go): one HMAC of a label
// under the approval key. It is in the console's and the sentinel's environment and deliberately not the agent's, so only a process holding
// it can mint. The sentinel is the one implementation: the console stores and shows receipts and asks the sentinel to verify them.
package provenance

import (
	"crypto/hmac"
	"crypto/sha256"
	"encoding/binary"
	"encoding/hex"
)

// Version leads every signed string, so a receipt minted under another layout verifies nowhere. There is no switch that accepts one.
const Version = "v1"

// keyLabel names what the derived key is for; marks and decisions derive theirs from the same approval key under other labels.
const keyLabel = "openassist/provenance/v1"

// The origins that carry a receipt. `agent` (the model's own words), `tool` and `outside` do not: forging a lower label gains nothing.
const (
	KindSystem = "system"
	KindOwner  = "owner"
	KindChild  = "child"
)

// Signed reports whether `kind` is one that carries a receipt.
func Signed(kind string) bool {
	return kind == KindSystem || kind == KindOwner || kind == KindChild
}

// SourceAPI is the source of an owner span that came in by the API face: it was vouched for under the owner's bearer, and a client assembled its words, so it
// verifies but is never the words an outbound string may be traced to.
const SourceAPI = "api"

// SourceLegacy is the source of an owner span the console vouched for once, for a row that predates receipts.
const SourceLegacy = "legacy"

// Span is one piece of text and the place it sits: the conversation, the run that wrote it, its position in the thread, who it is from and
// what it says. Source is the first-hand name behind the kind (the chat for the owner, the child's trace for a child). The text is bound by
// its sha256, so a span can be checked from the hash alone, which is how the thread's long rows are presented.
type Span struct {
	Session string
	Trace   string
	Seq     int64
	Kind    string
	Source  string
	// Text is hashed when SHA256 is empty; SHA256 is the lowercase hex of the digest of the whole text.
	Text   string
	SHA256 string
}

// Digest is the span's text hash: the one given, or the digest of the text.
func (s Span) Digest() string {
	if s.SHA256 != "" {
		return s.SHA256
	}
	sum := sha256.Sum256([]byte(s.Text))
	return hex.EncodeToString(sum[:])
}

// Signer holds the derived key. A nil Signer (no approval key) mints and verifies nothing.
type Signer struct{ key []byte }

// New derives the provenance key from the approval key, or returns nil when there is none: a host install with no untrusted half has
// nothing to check a receipt against, and the callers read nil as "provenance is not enforced here".
func New(approval []byte) *Signer {
	if len(approval) == 0 {
		return nil
	}
	mac := hmac.New(sha256.New, approval)
	mac.Write([]byte(keyLabel))
	return &Signer{key: mac.Sum(nil)}
}

// Mint is the hex receipt for `s`, or "" for a kind that carries none or a nil Signer.
func (g *Signer) Mint(s Span) string {
	if g == nil || !Signed(s.Kind) {
		return ""
	}
	return hex.EncodeToString(g.tag(s))
}

// Verify reports whether `receipt` is the one this signer mints for exactly `s`. False for an unsigned kind, an empty or malformed receipt
// and a nil Signer; the comparison is constant-time.
func (g *Signer) Verify(s Span, receipt string) bool {
	if g == nil || !Signed(s.Kind) || receipt == "" {
		return false
	}
	got, err := hex.DecodeString(receipt)
	if err != nil {
		return false
	}
	return hmac.Equal(got, g.tag(s))
}

// tag is HMAC-SHA256(key, v ‖ session ‖ trace ‖ seq ‖ origin ‖ source ‖ sha256(text)). Each field is length-prefixed with four big-endian bytes, so
// no value can run into the next: a session, a trace or a source may hold any byte.
func (g *Signer) tag(s Span) []byte {
	mac := hmac.New(sha256.New, g.key)
	field := func(b []byte) {
		var n [4]byte
		binary.BigEndian.PutUint32(n[:], uint32(len(b)))
		mac.Write(n[:])
		mac.Write(b)
	}
	var seq [8]byte
	binary.BigEndian.PutUint64(seq[:], uint64(s.Seq))
	field([]byte(Version))
	field([]byte(s.Session))
	field([]byte(s.Trace))
	field(seq[:])
	field([]byte(s.Kind))
	field([]byte(s.Source))
	field([]byte(s.Digest()))
	return mac.Sum(nil)
}
