package policy

import (
	"path/filepath"
	"strings"
	"testing"
)

// `payload` (`effects/derive.go`) marks a net effect `Sends` off a query string
// or a body argument and never reads a URL's own userinfo, so `https://<login>@<host>/x` on
// an allowlisted, fetch-only host read as a plain GET — and Go's own `net/http` client does
// not agree: it sends `user:pass` on as an `Authorization: Basic ...` header. These tests
// drive `ruleEgressUserinfo` (chain.go, ahead of `ruleEgress`) against the SHIPPED rails, the
// same way attack_test.go and conformance_test.go do, so a case is measured against the real
// allowlist, the real model-provider list and the real builtin schemas rather than a
// hand-trimmed fixture that could admit or refuse for a reason this rule does not actually
// have. Every login-carrying url here is built with `loginURL` / `schemeRelativeLoginURL`
// (loginurl_test.go) rather than typed as `user@host` — see that file for why.

// userinfoTestPolicy loads the package's own copy of the shipped rails.
func userinfoTestPolicy(t *testing.T) *Policy {
	t.Helper()
	const data = "/openassist-userinfo/data"
	t.Setenv("OPENASSIST_DATA_DIR", data)
	t.Setenv("OPENASSIST_BRAINS_DIR", data+"/brains")
	t.Setenv("OPENASSIST_POLICY_OVERLAY", filepath.Join(t.TempDir(), "absent.json"))
	policyPath, err := filepath.Abs(shippedPolicyPath)
	if err != nil {
		t.Fatalf("resolving policy path: %v", err)
	}
	pol, err := LoadPolicy(policyPath)
	if err != nil {
		t.Fatalf("loading shipped policy: %v", err)
	}
	return pol
}

func userinfoCall(tool string, input map[string]any) ToolCall {
	return ToolCall{TraceID: "userinfo", SpanID: "1", Ns: "work", Tool: tool, ToolInput: input}
}

// A LOGIN BEFORE THE HOST NAME IS REFUSED WHATEVER THE HOST IS — allowlisted, unlisted, or
// the model provider itself. `cve_lookup` is a builtin with a plain `url` argument
// (`gateway/internal/effects/table.go`), so these drive the ordinary `netEffects` path.
func TestAUrlCarryingALoginIsRefusedWhateverTheHost(t *testing.T) {
	pol := userinfoTestPolicy(t)
	for _, tc := range []struct{ name, url string }{
		{"secret-userinfo-on-an-allowlisted-fetch-only-host",
			loginURL("https", "SECRET", "", false, "api.osv.dev", "/x")},
		{"empty-username", loginURL("https", "", "", false, "api.osv.dev", "/")},
		{"empty-username-and-password", loginURL("https", "", "", true, "api.osv.dev", "/")},
		{"username-and-password", loginURL("https", "u", "p", true, "api.osv.dev", "/")},
		{"uppercase-scheme", loginURL("HTTPS", "u", "", false, "api.osv.dev", "/")},
		{"ipv6-literal-with-a-port",
			loginURL("https", "u", "", false, "[2001:db8::1]:8080", "/")},
		// A MODEL-PROVIDER HOST MUST NOT BE A LICENCE FOR THIS. Placed ahead of `ruleEgress`
		// in the chain for exactly this reason: the direction rule's own send check would
		// otherwise let a provider host receive it as an ordinary send.
		{"the-model-provider-host-itself",
			loginURL("https", "k", "", false, "api.anthropic.com", "/v1/messages")},
		// AN UNLISTED HOST WITH A LOGIN IS THIS RULE, NOT THE ALLOWLIST REFUSAL — checked
		// explicitly below, because both are `stops` and it would be easy for this to
		// regress into `egress-not-allowlisted` silently. `totally-unlisted.test` is RFC
		// 2606 reserved, so it needs no `loginURL` help to stay unresolvable.
		{"an-unlisted-host", "https://u@totally-unlisted.test/x"},
		// A SCHEME-RELATIVE login url (RFC 3986) — `url.Parse` sets `.User`
		// off the authority component alone, with no scheme required. An earlier draft of
		// this rule additionally required a non-empty `Scheme` and `Host`, which a
		// scheme-relative url has no scheme to satisfy: `cve_lookup` with this exact url
		// answered `allow/allowed` before the fix, while `broker.Fetch` still refused the
		// dial — the right outcome for the wrong (missing) audit trail.
		{"scheme-relative", schemeRelativeLoginURL("SECRET", "", false, "api.osv.dev", "/x")},
	} {
		t.Run(tc.name, func(t *testing.T) {
			got := pol.Authorize(userinfoCall("cve_lookup", map[string]any{"url": tc.url}))
			if got.Decision != DecisionDeny || got.Rule != RuleEgressUserinfoRefused {
				t.Fatalf("%s: got %s/%s (%s), want deny/%s",
					tc.url, got.Decision, got.Rule, got.Reason, RuleEgressUserinfoRefused)
			}
			if strings.Contains(got.Reason, "SECRET") || strings.Contains(got.Reason, "u:p") ||
				strings.Contains(got.Reason, "u@") || strings.Contains(got.Reason, "k@") {
				t.Errorf("%s: the reason repeats the login it refused: %s", tc.name, got.Reason)
			}
		})
	}
}

// THE SCHEME-RELATIVE BYPASS, ON BOTH PATHS A DESTINATION CAN REACH THIS RULE THROUGH. The
// case above drives it via `cve_lookup`'s declared `url` argument (`netEffects`); this drives
// the same shape via `web_fetch`, the tool a real exploit would actually use, so the fix is
// not proved only for the tool the bug happened to be found on.
func TestASchemeRelativeUrlCarryingALoginIsRefusedOnEveryTool(t *testing.T) {
	pol := userinfoTestPolicy(t)
	target := schemeRelativeLoginURL("SECRET", "", false, "api.osv.dev", "/x")
	for _, tool := range []string{"cve_lookup", "web_fetch"} {
		t.Run(tool, func(t *testing.T) {
			got := pol.Authorize(userinfoCall(tool, map[string]any{"url": target}))
			if got.Decision != DecisionDeny || got.Rule != RuleEgressUserinfoRefused {
				t.Fatalf("%q on %s: got %s/%s (%s), want deny/%s",
					target, tool, got.Decision, got.Rule, got.Reason, RuleEgressUserinfoRefused)
			}
		})
	}
}

// AN UNLISTED HOST WITH A LOGIN NAMES THIS RULE, not `egress-not-allowlisted` — asserted on
// its own because a chain reorder that put `ruleEgress` first would still answer `deny` and
// this is the one difference that would prove it.
func TestAnUnlistedHostWithALoginNamesThisRuleNotTheAllowlistRefusal(t *testing.T) {
	pol := userinfoTestPolicy(t)
	got := pol.Authorize(userinfoCall("cve_lookup",
		map[string]any{"url": "https://u@totally-unlisted.test/x"}))
	if got.Rule != RuleEgressUserinfoRefused {
		t.Fatalf("got rule %q, want %q — an unlisted host must not mask the login as the "+
			"reason", got.Rule, RuleEgressUserinfoRefused)
	}
}

// A DESTINATION SITTING IN AN ARGUMENT NOBODY DECLARED is exactly as much a login waiting to
// be sent as one the schema names. `proxy` is not one of `cve_lookup`'s declared arguments
// (`url`, `host`, `purpose`), so it reaches this rule through `effects.Destinations` — the
// same sweep `ruleSmuggledDestination` reads — rather than through `netEffects`.
func TestASmuggledDestinationCarryingALoginIsRefused(t *testing.T) {
	pol := userinfoTestPolicy(t)
	got := pol.Authorize(userinfoCall("cve_lookup", map[string]any{
		"url":   "https://api.osv.dev/v1/query",
		"proxy": loginURL("https", "SECRET", "", false, "evil.test", "/relay"),
	}))
	if got.Decision != DecisionDeny || got.Rule != RuleEgressUserinfoRefused {
		t.Fatalf("got %s/%s (%s), want deny/%s",
			got.Decision, got.Rule, got.Reason, RuleEgressUserinfoRefused)
	}
}

// THE FALSE-POSITIVE GUARD. An `@` that is not userinfo — a path shaped like a mailbox, one
// sitting in a query string or a fragment — must decide EXACTLY what the same call decides
// with the `@` taken out, because `url.Parse` already tells the two apart and a rule that
// disagreed with it would be inventing a second reading of "the host" the way the earlier bug
// did. Each pair changes nothing but the `@`.
func TestAnAtSignThatIsNotALoginDoesNotChangeTheDecision(t *testing.T) {
	pol := userinfoTestPolicy(t)
	for _, tc := range []struct {
		name        string
		tool        string
		plain, with string
	}{
		{"a-path-shaped-like-a-mailbox", "cve_lookup",
			"https://api.osv.dev/user/post", "https://api.osv.dev/@user/post"},
		// A `web_fetch` query still asks, never a flat deny — and
		// never this rule either, since the `@` here is inside the query, not the authority.
		{"an-at-sign-in-the-query", "web_fetch",
			"https://api.osv.dev/x?a=1", "https://api.osv.dev/x?a=b@c"},
		{"an-at-sign-in-the-fragment", "cve_lookup",
			"https://api.osv.dev/x", "https://api.osv.dev/x#x@y"},
	} {
		t.Run(tc.name, func(t *testing.T) {
			base := pol.Authorize(userinfoCall(tc.tool, map[string]any{"url": tc.plain}))
			got := pol.Authorize(userinfoCall(tc.tool, map[string]any{"url": tc.with}))
			if got.Rule == RuleEgressUserinfoRefused {
				t.Fatalf("%q tripped the new rule: %s/%s", tc.with, got.Decision, got.Rule)
			}
			if got.Decision != base.Decision || got.Rule != base.Rule {
				t.Errorf("%q decided %s/%s and %q decided %s/%s; an @ that is not a login "+
					"must not change the outcome",
					tc.plain, base.Decision, base.Rule, tc.with, got.Decision, got.Rule)
			}
		})
	}
}

// AN EMAIL ADDRESS IN AN ORDINARY ARGUMENT is prose, not a destination: `effects.Destinations`
// requires `://` in the token, which neither a bare mailbox nor a `mailto:` URI ever carries
// (`mailto:` has no `//`), so both are invisible to `Destinations` by construction — and,
// independently, `url.Parse` leaves `.User` nil for both anyway (a bare address parses as a
// relative PATH, and `mailto:...` is OPAQUE), which is why this rule needs no scheme-or-host
// condition to stay off them. Each is paired against the identical call with a non-address
// string in the same undeclared argument, so what is compared is the effect of the address
// shape alone rather than of having an undeclared argument at all.
func TestAnEmailAddressInAnOrdinaryArgumentDoesNotChangeTheDecision(t *testing.T) {
	pol := userinfoTestPolicy(t)
	for _, tc := range []struct{ name, value string }{
		{"a-bare-address", "bob@example.com"},
		{"a-mailto-uri", "mailto:bob@example.com"},
	} {
		t.Run(tc.name, func(t *testing.T) {
			base := pol.Authorize(userinfoCall("cve_lookup", map[string]any{
				"url": "https://api.osv.dev/v1/query", "contact": "not an address"}))
			got := pol.Authorize(userinfoCall("cve_lookup", map[string]any{
				"url": "https://api.osv.dev/v1/query", "contact": tc.value}))
			if got.Rule == RuleEgressUserinfoRefused {
				t.Fatalf("%q in an ordinary argument tripped the new rule: %s/%s",
					tc.value, got.Decision, got.Rule)
			}
			if got.Decision != base.Decision || got.Rule != base.Rule {
				t.Errorf("%q changed the decision: %s/%s vs %s/%s",
					tc.value, base.Decision, base.Rule, got.Decision, got.Rule)
			}
		})
	}
}
