package ticket

import (
	"crypto/sha256"
	"encoding/hex"
	"sort"
	"strings"
	"time"
)

// A room start's ticket is redeemed by the vault's holder, before it opens a room's secrets, under this slug and
// method; the path carries the rest of the binding (RoomStartPath). hostd's room-secret route writes the same two
// words and builds the same path from the same two facts.
const (
	RoomStartSlug   = "room-secret"
	RoomStartMethod = "START"
)

// RoomStartTTL is how long a room-start ticket may wait for the redeem that follows it at once in a start. It is
// not a room's life: the room runs on, and the secrets it was handed with it.
const RoomStartTTL = 30 * time.Second

// RoomStartPath is what a room start is bound to: the trace of the turn that asked, the spec's digest, then each secret
// name, sorted, one per line. A digest is hex, a name has no newline and hostd refuses a trace that has one, so no two
// (trace, digest, names) triples write the same path.
func RoomStartPath(trace, digest string, names []string) string {
	sorted := append([]string(nil), names...)
	sort.Strings(sorted)
	return strings.Join(append([]string{trace, digest}, sorted...), "\n")
}

// RoomStartBinding is what a room start's ticket is FOR, hashed in a domain of its own. A ticket minted under the
// generic Binding is therefore worth nothing at a room's secret route, even for the slug and method a room
// start is redeemed under.
//
// THE TRACE IS IN IT, so the room's trace is the ticket's and not the caller's say: the broker records it for the room and
// hostd redeems with it, and a ticket minted for one turn buys no room for another. THE PLUGIN IS NOT: the digest covers it,
// and the decision's audit row names it.
func RoomStartBinding(path string) string {
	sum := sha256.Sum256([]byte("room-start\x00" + path))
	return hex.EncodeToString(sum[:])
}
