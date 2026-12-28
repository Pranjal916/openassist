package policy

import (
	"regexp"
	"testing"
)

// A DENIAL'S REASON MUST STAND ALONE.
//
// `Rule` and `Reason` both ride the wire (`api/v1/request.go`), and the two paths that speak
// for the model render them differently. For `bash` — and for any call the gate refuses
// before dispatch — `core/agent/dispatch.py` prefixes the model's own message with the
// rule id itself: `f"Denied by policy [{rule}]: {reason}"`. `core/agent/render.py`
// `not_run_sentence` prints the OTHER shape, `f"Refused: {reason}"` with no rule id attached,
// for a gateway-performed tool (`web_fetch`, `web_search`) the broker itself would not run.
// So a rule id that lives only in the structured field is a rule id nobody reading THAT
// sentence can act on. For a rule whose answer depends on THIS MACHINE'S configuration (its
// policy file's allow/deny lists, or whether an OS sandbox happens to exist), the reason has
// to carry both its own id and where the answer is set, or the refusal cannot be told apart
// from a bug.
//
// THE SHAPE, NOT A BAG OF SUBSTRINGS. A reason could contain "config/policy.json" and
// "tool-denied" as two unrelated words — in a sentence about something else entirely — and a
// plain Contains check would call that a pass. `ruleIDPhrase` and `recoursePhrase` require
// the rule id to appear as the words "rule <id>" and the recourse to appear as one of the two
// clauses this epic standardised on, so a future edit that keeps both WORDS but breaks the
// SENTENCE joining them fails here.
//
// This does not ask every rule to do this — a structural refusal like
// `names-this-gateways-own-credential` is a closed door for a reason that never varies by
// machine, and its sentence already says what it protects.
//
// THE THREE MACHINE WRITE-PATH DENIALS (`paths.MachineWriteDenies`) ARE DELIBERATELY NOT
// HERE. A write into `/opt/homebrew`, `/usr/local` or `/Library/LaunchAgents` falls through
// `outsideWriteHolds` to `ruleContainment`'s plain refusal — `Rule: RulePathOutsideNamespace,
// Reason: "path %q resolves outside %s"` — the same rule id and shape as any other path
// outside a granted root. Its reason makes no claim about an OS sandbox, a syscall, or any
// machine-specific pattern list; "these three paths are refused" is true on every OS this
// binary runs on, unconditionally, so it is not one of the claims this epic found to be
// environment-dependent and there is nothing here for this wall to check.
func ruleIDPhrase(id string) *regexp.Regexp {
	return regexp.MustCompile(`\brule ` + regexp.QuoteMeta(id) + `\b`)
}

// recoursePhrase is one of the two clauses the recourse wording is standardised on: a
// policy-file-governed rule says only the owner edits the file, and the shell redirect names
// the tool that answers the question instead.
var recoursePhrase = map[string]*regexp.Regexp{
	RuleToolDenied:     regexp.MustCompile(`only the owner edits`),
	RuleToolNotAllowed: regexp.MustCompile(`only the owner edits`),
	RuleShellNetworkHasATool: regexp.MustCompile(
		`call "?` + regexp.QuoteMeta(localFetchToolName) + `"? instead`),
}

func TestEnvironmentDependentDenialsNameThemselvesAndTheirRecourse(t *testing.T) {
	cases := []struct {
		name   string
		rule   string
		policy *Policy
		call   ToolCall
	}{
		{
			name: "tool-denied",
			rule: RuleToolDenied,
			policy: &Policy{Version: 6, Deny: []string{"Write"}, Allow: []string{"Write"},
				Namespaces: map[string]NamespacePolicy{"work": {}}},
			call: ToolCall{Tool: "Write", Ns: "work",
				ToolInput: map[string]any{"file_path": "note.md", "content": "hi"}},
		},
		{
			name: "tool-not-allowed",
			rule: RuleToolNotAllowed,
			policy: &Policy{Version: 6, Allow: []string{"Write"},
				Namespaces: map[string]NamespacePolicy{"work": {}}},
			call: ToolCall{Tool: "Bash", Ns: "work",
				ToolInput: map[string]any{"command": "echo hi"}},
		},
		{
			name:   "shell-network-has-a-tool",
			rule:   RuleShellNetworkHasATool,
			policy: socketPolicy(shipsAsDoomed),
			call: ToolCall{Ns: "work", Tool: "Bash",
				ToolInput: map[string]any{"command": "curl -sS https://example.com"}},
		},
	}

	for _, c := range cases {
		t.Run(c.name, func(t *testing.T) {
			got := c.policy.Authorize(c.call)
			if got.Decision != DecisionDeny || got.Rule != c.rule {
				t.Fatalf("answered %v/%s, wanted deny/%s", got.Decision, got.Rule, c.rule)
			}
			// THE ASSERTION IS ON THE RENDERED SENTENCE, not the structured field: that is
			// the one a caller with no access to `got.Rule` actually reads.
			if !ruleIDPhrase(c.rule).MatchString(got.Reason) {
				t.Errorf("reason does not say %q: %s", "rule "+c.rule, got.Reason)
			}
			if !recoursePhrase[c.rule].MatchString(got.Reason) {
				t.Errorf("reason does not carry %s's standardised recourse clause: %s",
					c.rule, got.Reason)
			}
		})
	}
}
