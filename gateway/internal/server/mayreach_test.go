package server

import (
	"strings"
	"testing"

	"openassist/gateway/internal/policy"
)

// mayReachPolicy admits one host by name, the fetch tool, and nothing else.
func mayReachPolicy(scratch string) *policy.Policy {
	return &policy.Policy{
		Version: 1, Allow: []string{"web_fetch"},
		EgressAllowlist: []string{"pypi.org"},
		Ask:             map[string]string{policy.AskRead: policy.PostureAsk}, // a host off the list is a card, which a redirect cannot answer
		Namespaces:      map[string]policy.NamespacePolicy{"work": {ExtraRoots: []string{scratch}}},
	}
}

func mayReachCall(scratch, url string) policy.ToolCall {
	return policy.ToolCall{
		TraceID: "t-1", Ns: "work", Tool: "web_fetch", SpanID: "s-1", Cwd: scratch,
		ToolInput: map[string]any{"url": url},
	}
}

// A REDIRECT IS DECIDED FRESH, NOT INHERITED. The url the caller asked for may be
// allowlisted; wherever it redirects to is a different question, walked through the whole
// chain again (execute.go's mayReach).
func TestMayReachDecidesARedirectAgainstTheAllowlist(t *testing.T) {
	data, scratch := runScratch(t)
	srv, _ := executeServer(t, data, mayReachPolicy(scratch), true)
	pol := mayReachPolicy(scratch)
	call := mayReachCall(scratch, "https://pypi.org/simple/pkg")

	if err := srv.mayReach(call, pol, "https://evil.test/pkg"); err == nil {
		t.Fatal("a redirect to a host off the allowlist was allowed")
	}

	if err := srv.mayReach(call, pol, "https://pypi.org/simple/other"); err != nil {
		t.Errorf("a redirect to the allowlisted host was refused: %v", err)
	}
}

// A REDIRECT CARRIES NO TAP, AND SAYS SO AS THE ALLOWLIST, NOT AS A FAILED SIGNATURE. The
// call presents a genuine approval for the url it was asked about; `mayReach` strips the
// approval fields before deciding a different url, because a tap signed for one destination
// is not a tap for wherever it redirects. Left unstripped, the redirect's own url would fail
// to verify against that tap's digest and would be refused by the tag instead of by the
// allowlist — the wrong rule, for the right refusal.
func TestMayReachStripsTheTapBeforeDecidingARedirect(t *testing.T) {
	t.Setenv("OPENASSIST_APPROVAL_KEY", spendKey)
	policy.ForgetSpentApprovals()
	t.Cleanup(policy.ForgetSpentApprovals)

	data, scratch := runScratch(t)
	srv, _ := executeServer(t, data, mayReachPolicy(scratch), true)
	pol := mayReachPolicy(scratch)
	call := signedTap(mayReachCall(scratch, "https://pypi.org/simple/pkg"), "201")

	err := srv.mayReach(call, pol, "https://evil.test/pkg")
	if err == nil {
		t.Fatal("a redirect to a host off the allowlist was allowed")
	}
	if !strings.Contains(err.Error(), "not on the list of hosts") {
		t.Errorf("error = %q, want it refused as an unlisted host", err.Error())
	}
	if strings.Contains(err.Error(), "does not verify against these exact arguments") {
		t.Errorf("error = %q — the redirect was refused by the stale tap's signature, not "+
			"by the allowlist", err.Error())
	}
}

// THE SAME URL IS NEVER ASKED AGAIN, and a url one character different from it is a
// different destination asked fresh. The first is how a fetch does not present the tap that
// authorised it a second time to itself, at its own first dial; the second is the allowlist's
// ordinary job.
func TestMayReachTheSameURLIsNotReaskedAndADifferentOneIs(t *testing.T) {
	data, scratch := runScratch(t)
	srv, _ := executeServer(t, data, mayReachPolicy(scratch), true)
	pol := mayReachPolicy(scratch)
	original := "https://evil.test/pkg"
	call := mayReachCall(scratch, original)

	if err := srv.mayReach(call, pol, original); err != nil {
		t.Errorf("the url just decided was asked about again and refused: %v", err)
	}
	if err := srv.mayReach(call, pol, original+"x"); err == nil {
		t.Error("a url one character different from the one decided was allowed unasked")
	}
}

// A REDIRECT TO A PLACE ONLY THIS MACHINE OR ITS NETWORK ANSWERS IS REFUSED WHATEVER THE OWNER SET `read` TO: an unlisted public host passes by
// default, a redirect to the metadata address, a private range or a local name never does.
func TestMayReachRefusesARedirectToAPrivateAddressWhateverReadIsSetTo(t *testing.T) {
	data, scratch := runScratch(t)
	pol := mayReachPolicy(scratch)
	pol.Ask = nil
	srv, _ := executeServer(t, data, pol, true)
	call := mayReachCall(scratch, "https://pypi.org/simple/pkg")
	for _, to := range []string{"http://169.254.169.254/latest/meta-data/", "http://10.123.0.10/admin", "http://127.0.0.1:8080/", "http://nas01.home.arpa/", "http://localhost/"} {
		if err := srv.mayReach(call, pol, to); err == nil {
			t.Errorf("a redirect to %s was allowed", to)
		}
	}
	if err := srv.mayReach(call, pol, "https://example.com/pkg"); err != nil {
		t.Errorf("a redirect to a public host was refused with read at its default: %v", err)
	}
}

// A HOP THAT WOULD BE A CARD SAYS HOW TO ASK: a redirect cannot raise a card mid-fetch, so the error the model reads names the
// address and tells it to fetch that address itself, which is a card the owner can answer.
func TestMayReachTellsTheModelHowToAskForAHopThatWouldBeACard(t *testing.T) {
	data, scratch := runScratch(t)
	srv, _ := executeServer(t, data, mayReachPolicy(scratch), true)
	err := srv.mayReach(mayReachCall(scratch, "https://pypi.org/simple/pkg"), mayReachPolicy(scratch), "https://files.example.org/pkg.tar.gz")
	if err == nil {
		t.Fatal("a redirect to a host the owner asks about was followed")
	}
	if !strings.Contains(err.Error(), "fetch that address itself to ask") || !strings.Contains(err.Error(), "https://files.example.org/pkg.tar.gz") {
		t.Errorf("error = %q, want the address and how to ask for it", err.Error())
	}
}
