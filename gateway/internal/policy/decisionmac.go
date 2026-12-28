package policy

import (
	"crypto/hmac"
	"crypto/sha256"
	"encoding/binary"
	"encoding/hex"
	"fmt"
	"os"
	"strings"

	"openassist/gateway/internal/digest"
)

// The guard's half of "a human decided this", and the half that binds. core signs an approval
// row when it is decided, keyed by OPENASSIST_APPROVAL_KEY, minted into .env.web and
// .env.gateway and deliberately not .env.cell, because the cell mounts the database that row
// lives in read-write (core/security/decision_mac carries the reasoning and computes the same
// string). The check has to be here because the resume runs in the room
// (core/scheduler/daemon), so code that has taken the room can skip its own verification;
// this process cannot be skipped. It says a process holding the door's key wrote the
// decision, not that a human looked at the card.
const approvalKeyEnv = "OPENASSIST_APPROVAL_KEY"

// SingleProcessEnv is what a container that runs every half in one process sets, so the
// keyless refusal below does not stop it. The Python twin is core/security/decision_mac.
const SingleProcessEnv = "OPENASSIST_SINGLE_PROCESS"

// decisionTagVersion leads every signed string. A tag minted before the content was bound
// has no version and verifies nowhere; there is deliberately no switch that accepts one.
const decisionTagVersion = "v2"

func approvalKey() []byte {
	return []byte(strings.TrimSpace(os.Getenv(approvalKeyEnv)))
}

// liveFingerprint is sha256 over the call IN FRONT OF THIS PROCESS — its tool, its arguments
// and where it runs. Everything an approval binds is compared against this, never against a
// fingerprint the caller supplied.
func liveFingerprint(c ToolCall) string {
	return digest.InputSHA256(c.Tool, c.ToolInput, digest.Context{Ns: c.Ns, Cwd: c.Cwd})
}

// decisionTagMatches recomputes the tag over the fields the caller presents and the
// fingerprint of the call itself, and compares it. The content is the call's own, recomputed
// here: a tag over the approval's id, trace, span and tool alone could be paired with any
// arguments, so the tap would be spent on a call nobody was shown. Trace and span are the
// call's own too, since core keys an approval row on that pair.
//
// The joined string and separator are in lockstep with core/security/decision_mac, pinned by
// `gateway/testdata/decision-mac.json`. `|` cannot appear in any bound field: two are
// integers, three are hex, the version is a constant and the tool is a registered name.
func decisionTagMatches(c ToolCall, content string) bool {
	key := approvalKey()
	if len(key) == 0 || c.ApprovalMAC == "" {
		return false
	}
	want := decisionTag(key, c.ApprovalID, c.TraceID, c.SpanID, c.ApprovedTool,
		c.ApprovalDecidedAt, content, c.ApprovalScope)
	return hmac.Equal([]byte(want), []byte(c.ApprovalMAC))
}

// decisionTag is the hex MAC core writes for one approved decision. The scope is signed only
// when it widens (a `run`, `mark`, `chat` or `chat-prefix` tag carries one more field), so a room that rewrites `once` to
// a wider scope breaks the comparison. Any other scope word signs as none.
func decisionTag(key []byte, id, trace, span, tool, decidedAt, content, scope string) string {
	parts := []string{decisionTagVersion, id, trace, span, tool, "approved", decidedAt, content}
	if scope == ScopeRun || scope == ScopeMark || scope == ScopeChat || scope == ScopeChatPrefix {
		parts = append(parts, scope)
	}
	mac := hmac.New(sha256.New, key)
	mac.Write([]byte(strings.Join(parts, "|")))
	return hex.EncodeToString(mac.Sum(nil))
}

const previewTagVersion = "preview-v3"

// PreviewExtra is what a private-data card shows beyond the action's text: the structured match (class, source, would, masked: never the value),
// the lines that say what leaves, the labels of what the session read before it (From), and the host the call goes to (To). It rides the held
// spool and the tag covers all of it, so a room that rewrites one of these columns breaks the tag and the card can only be denied. The zero value
// is a card with none, and its three parts are empty in the tag.
type PreviewExtra struct {
	Match   *PrivateMatch
	Leaves  []string
	Sources []string
	Host    string
}

// canonHex is the hash of a list of strings, each preceded by its length as four big-endian bytes, so no value can run into the next and the
// result holds no `|`. Pinned by `gateway/testdata/decision-mac.json`; `decision_mac._canon` is the Python twin.
func canonHex(parts []string) string {
	h := sha256.New()
	for _, p := range parts {
		var n [4]byte
		binary.BigEndian.PutUint32(n[:], uint32(len(p)))
		h.Write(n[:])
		h.Write([]byte(p))
	}
	return hex.EncodeToString(h.Sum(nil))
}

// parts are the three fields the tag carries after the fingerprint: the private block, the sources and the host, each a hash or empty.
func (e PreviewExtra) parts() (private, sources, host string) {
	if e.Match != nil || len(e.Leaves) > 0 {
		fields := []string{"n", "", "", "", ""}
		if e.Match != nil {
			fields = []string{"m", e.Match.Class, e.Match.Source, e.Match.Would, e.Match.Masked}
		}
		private = canonHex(append(fields, e.Leaves...))
	}
	if len(e.Sources) > 0 {
		sources = canonHex(e.Sources)
	}
	if e.Host != "" {
		host = canonHex([]string{e.Host})
	}
	return private, sources, host
}

// PreviewMAC binds the text a card will show to the call it is a card for, or "" where no key
// is held. The door signs a tap over the fingerprint of the held arguments while the card shows
// this process's rendering of them (`action`), so rewriting the rendering alone would leave
// the tap agreeing while the owner reads a different call. The tag is minted where the
// rendering is made, over rendering and fingerprint together, and the door verifies it before
// offering approve (core/security/approvals.card_view). It also covers a private-data card's From, To and
// What-leaves (PreviewExtra). THE TRACE IS BOUND TOO, hashed on its own: a call id repeats across runs, so a rendering tagged for one run and
// copied by the room under another's span would otherwise verify there. `action` is last but one of the fields that can hold any byte and every
// field after it is a hash or empty, so the boundary is unambiguous from the right. Pinned by `gateway/testdata/decision-mac.json`.
func PreviewMAC(trace, span, tool, action, content string, extra PreviewExtra) string {
	key := approvalKey()
	if len(key) == 0 {
		return ""
	}
	private, sources, host := extra.parts()
	mac := hmac.New(sha256.New, key)
	mac.Write([]byte(strings.Join(
		[]string{previewTagVersion, span, tool, action, content, private, sources, host, canonHex([]string{trace})}, "|")))
	return hex.EncodeToString(mac.Sum(nil))
}

// decisionTagRequired reports whether an unverified spend is refused rather than tolerated. It
// is keyed on the key itself: a deployment that mints one has decided decisions are signed,
// while a host install with no key has no untrusted half and could not verify anything anyway.
func decisionTagRequired() bool {
	return len(approvalKey()) > 0
}

// KeylessRefusal is the reason a gateway in a container will not start, or nil. A container
// without the key would skip every check above and accept any decision the room wrote, so a
// missing line is a refusal to start. A container that runs every half in one process has no
// room and sets SingleProcessEnv; the host lane is unchanged.
func KeylessRefusal(inContainer bool) error {
	if !inContainer || len(approvalKey()) > 0 || os.Getenv(SingleProcessEnv) == "1" {
		return nil
	}
	return fmt.Errorf("%s is empty in this container, so no approval and no conversation receipt (thread_origin.go) could be verified; "+
		"run `bash deploy/mint-secrets.sh` to write it into sentinel.env, or set %s=1 if "+
		"this container runs every half in one process", approvalKeyEnv, SingleProcessEnv)
}
