package policy

import (
	"strings"
	"testing"
)

// THE WALL OF INVARIANT 4 FOR THE SHELL: an approval shows the exact action, so a shell call that carries no command line is refused,
// never held as a card. A bridge once handed over `bash({"arguments": "<the call's markup>"})`, the sentinel held it as
// `effect-not-understood`, and a card's action was the word "arguments". Every mode, both pause settings, the
// host shell and the runner: a call with no line is a refusal the model can act on, naming `command`.
func TestAShellCallWithNoCommandLineIsRefusedAndNeverACard(t *testing.T) {
	markup := `{"command":"find demo-env -type d | head -20"}}` + "\n</invoke>\n<invoke name=\"bash\">\n<parameter name=\"arguments\">{\"command\":\"ls\"}}"
	inputs := map[string]map[string]any{
		"markup in an arguments key": {"arguments": markup},
		"no arguments at all":        {},
		"an empty command":           {"command": "   "},
		"a command that is no text":  {"command": []any{"ls", "-la"}},
	}
	for _, mode := range []string{ModeManual, ModeAcceptEdits, ModeAuto} {
		for _, pause := range []bool{true, false} {
			for name, input := range inputs {
				for _, runner := range []bool{true, false} {
					p := demoChat(t, mode)
					p.PauseIrreversible = pause
					call := shellCall("/workspace", "t-turn-1", "s-empty", "")
					call.ToolInput = input
					if runner {
						call.RunnerBoot = "boot-1"
					}
					got := p.Authorize(call)
					if got.Decision != DecisionDeny {
						t.Errorf("%s (mode %s, pause %v, runner %v) answered %s/%s; a call with no line to show is refused: %s",
							name, mode, pause, runner, got.Decision, got.Rule, got.Reason)
						continue
					}
					if !strings.Contains(got.Reason, "command") {
						t.Errorf("%s (mode %s): the refusal does not say what to send again: %s", name, mode, got.Reason)
					}
				}
			}
		}
	}
}

// Negative control: the same chat's call that carries its line is not refused by this wall.
func TestAShellCallWithItsLineIsNotRefusedByTheNoLineWall(t *testing.T) {
	p := demoChat(t, ModeManual)
	got := p.Authorize(runnerLine("t-turn-1", "s-line", "ls -la"))
	if got.Decision == DecisionDeny {
		t.Fatalf("a shell call that carries its line was refused: %s/%s", got.Rule, got.Reason)
	}
}
