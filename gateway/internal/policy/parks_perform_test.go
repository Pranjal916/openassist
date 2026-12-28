package policy

import (
	"testing"
)

// A CALL UNDER A PERFORM CAPABILITY NEVER PARKS ("What can park"), whatever else is true of it: the sentinel stamps the kind from the capability, and a pause
// from such a call is refused with the sentence for an empty room, not filed as another card.
func TestACallUnderAPerformCapabilityIsRefusedNotParked(t *testing.T) {
	p, _ := parkRig(t)
	c := sendCall("h-perform", parkTaskPrincipal)
	c.Kind = "perform"
	wantRefusedForNobody(t, "a send under a perform capability", p.Authorize(c))
	c.Kind = ""
	if got := p.Authorize(c); !got.Parked {
		t.Fatalf("setup: the same send under an ordinary task capability is %s parked=%v", got.Decision, got.Parked)
	}
}
