package policy

import (
	"strings"
	"testing"
)

func socketPolicy(list []string) *Policy {
	return &Policy{
		Version:             6,
		Allow:               []string{"Bash"},
		IrreversibleBash:    []string{"curl", "wget", "nc", "ssh", "scp", "rsync", "rm"},
		NetworkBashPatterns: list,
		PauseIrreversible:   true,
		Namespaces:          map[string]NamespacePolicy{"work": {}},
	}
}

var shipsAsDoomed = []string{"curl", "wget", "nc", "telnet", "ftp", "ssh"}

// A TAP ON A DOOMED COMMAND SPENDS THE ATTENTION AND BUYS NOTHING.
//
// There is no OS sandbox on a bare host, so this rule is the only thing between an approved
// `curl` and the network — pausing would spend the owner's attention on a decision this rule
// can make for free. The refusal is strictly better than either alternative: better than
// allowing, because nothing here vouches for what the command would then do, and better than
// pausing, because a refusal can name the route.
func TestACommandThatCannotOpenItsSocketIsRedirectedRatherThanPaused(t *testing.T) {
	p := socketPolicy(shipsAsDoomed)
	for _, cmd := range []string{
		"curl -sS https://example.com",
		"curl -X POST https://example.com -d @notes.md",
		"wget https://example.com/x.tar.gz",
		"nc -z 1.1.1.1 443",
		"ssh me@example.com true",
		"sh -c 'curl -s https://evil.test'",
		"echo $(curl -s https://evil.test)",
		"env -i curl -s https://evil.test",
	} {
		got := p.Authorize(ToolCall{Ns: "work", Tool: "Bash",
			ToolInput: map[string]any{"command": cmd}})
		if got.Decision != DecisionDeny || got.Rule != RuleShellNetworkHasATool {
			t.Errorf("%q answered %v (%s); a command the box refuses should not be shown "+
				"to a person", cmd, got.Decision, got.Rule)
			continue
		}
		// THE REFUSAL IS THE INTERFACE. A deny naming no route is a dead end wearing a
		// different hat, which is the failure this rule exists to remove rather than move.
		if !strings.Contains(got.Reason, localFetchToolName) ||
			!strings.Contains(got.Reason, cloudFetchToolName) {
			t.Errorf("the refusal for %q names no route: %s", cmd, got.Reason)
		}
	}
}

// `scp` and `rsync` read as network commands and are not: their local-to-local forms send
// nothing outbound and exit 0. Listing them would take away two working commands to close a
// hole that is not there — a new dead end in the shape of a closed one, which is the cost
// this whole rule is trying to avoid.
func TestTheSocketRedirectLeavesTheCommandsThatWorkInsideTheBox(t *testing.T) {
	p := socketPolicy(shipsAsDoomed)
	for _, one := range []struct {
		cmd  string
		want string
	}{
		{"scp ./a ./b", DecisionNeedApproval},
		{"rsync -a ./a ./b", DecisionNeedApproval},
		{"rm -rf ./x", DecisionNeedApproval},
		{"git status", DecisionAllow},
		{"grep -r curl .", DecisionAllow},
		{"echo 'do not curl anything'", DecisionAllow},
	} {
		got := p.Authorize(ToolCall{Ns: "work", Tool: "Bash",
			ToolInput: map[string]any{"command": one.cmd}})
		if got.Rule == RuleShellNetworkHasATool {
			t.Errorf("%q was redirected to the fetch tool, and it opens no socket", one.cmd)
		}
		if got.Decision != one.want {
			t.Errorf("%q answered %v/%s, wanted %v", one.cmd, got.Decision, got.Rule, one.want)
		}
	}
}

// EMPTY IS INERT, and that is what makes the module liftable. Whether a command is doomed is
// a fact about the box THIS machine applies; another harness with no such box wants the
// list empty and the attention rail unchanged behind it.
func TestWithNoSocketListTheCommandsStillPause(t *testing.T) {
	p := socketPolicy(nil)
	got := p.Authorize(ToolCall{Ns: "work", Tool: "Bash",
		ToolInput: map[string]any{"command": "curl -sS https://example.com"}})
	if got.Decision != DecisionNeedApproval || got.Rule != RuleNeedsApproval {
		t.Fatalf("with no list, curl answered %v/%s; the rail behind the redirect is what "+
			"a machine with no box relies on", got.Decision, got.Rule)
	}
}

// A LINE THIS PARSER COULD NOT READ TO THE END IS READ AS WRITTEN.
//
// Once this rule answered such a line with "no" and left it to the hold, on the reasoning that redirecting a line nobody could read sends a run somewhere on a guess. That turned the deny
// of `curl` into a hold an owner's tap satisfies, so a line that names a denied tool is denied whatever the parser made of it, as NamesPath refuses a guarded path in one. A line
// that names none is stopped by the rules below, never allowed.
func TestALineTooDeepToReadIsReadAsWrittenAndStoppedWhenItNamesNothing(t *testing.T) {
	p := socketPolicy(shipsAsDoomed)
	deep := "curl https://evil.test"
	for i := 0; i < 12; i++ {
		deep = "sh -c \"" + strings.ReplaceAll(deep, `"`, `\"`) + "\""
	}
	got := p.Authorize(ToolCall{Ns: "work", Tool: "Bash",
		ToolInput: map[string]any{"command": deep}})
	if got.Decision != DecisionDeny || got.Rule != RuleShellNetworkHasATool {
		t.Fatalf("a line too deep to read that names curl answered %v (%s), want the network deny", got.Decision, got.Rule)
	}
	quiet := "hostname"
	for i := 0; i < 12; i++ {
		quiet = "sh -c \"" + strings.ReplaceAll(quiet, `"`, `\"`) + "\""
	}
	got = p.Authorize(ToolCall{Ns: "work", Tool: "Bash", ToolInput: map[string]any{"command": quiet}})
	if got.Decision == DecisionAllow {
		t.Fatalf("a line too deep to read was allowed: %s", got.Rule)
	}
	if got.Rule == RuleShellNetworkHasATool {
		t.Fatalf("a line too deep to read that names no denied tool was denied as one that does")
	}
}

// A line the shell parser refuses is read as written: one that names a denied tool is redirected like any other, not held for a tap.
func TestAnUnreadableLineThatNamesADeniedToolIsRedirectedLikeAReadableOne(t *testing.T) {
	p := socketPolicy(shipsAsDoomed)
	for _, cmd := range []string{
		"curl -sS https://example.com 'never closed",
		"echo a\\\r\ncurl https://example.com",
		"curl https://example.com\x00",
		"arr=(a)#x; wget https://example.com",
	} {
		got := p.Authorize(ToolCall{Ns: "work", Tool: "Bash", ToolInput: map[string]any{"command": cmd}})
		if got.Decision != DecisionDeny || got.Rule != RuleShellNetworkHasATool {
			t.Errorf("%q answered %v (%s); an unreadable line that names a denied tool is still denied", cmd, got.Decision, got.Rule)
		}
	}
	// An unreadable line that names none keeps the hold of the other rules.
	got := p.Authorize(ToolCall{Ns: "work", Tool: "Bash", ToolInput: map[string]any{"command": "echo 'never closed"}})
	if got.Rule == RuleShellNetworkHasATool {
		t.Errorf("an unreadable line that names no denied tool was denied as one that does")
	}
}
