package policy

import (
	"strings"
	"testing"
)

// THE STRICT SHELL READER IN SHADOW (docs/specs/shell-allowlist.md, "What ships today: shadow"). The key is one string; in `shadow` the reader's answer rides on the audit row and nothing else moves.

func TestTheShippedPolicyRunsTheStrictShellReaderInShadow(t *testing.T) {
	if got := shippedPolicy(t).ShellReader; got != ShellReaderShadow {
		t.Errorf("shell_reader is %q in the shipped policy, want %q: the shadow rows are the gate to the next phase", got, ShellReaderShadow)
	}
}

// There is no enforce, and a typo is not a quiet off.
func TestTheLoaderRefusesAShellReaderModeItDoesNotBuild(t *testing.T) {
	raw := shippedPolicyText(t)
	const key = `"shell_reader": "shadow"`
	if !strings.Contains(raw, key) {
		t.Fatalf("the shipped policy no longer carries %s", key)
	}
	for _, mode := range []string{"enforce", "Shadow", "on", "true", ""} {
		if mode == "" {
			continue
		}
		if _, err := loadFromText(t, strings.Replace(raw, key, `"shell_reader": "`+mode+`"`, 1)); err == nil {
			t.Errorf("shell_reader %q was accepted", mode)
		}
	}
	for _, ok := range []string{`"shell_reader": "off"`, `"shell_reader": "shadow"`} {
		if _, err := loadFromText(t, strings.Replace(raw, key, ok, 1)); err != nil {
			t.Errorf("%s was refused: %v", ok, err)
		}
	}
	if _, err := loadFromText(t, strings.Replace(raw, key+",\n", "", 1)); err != nil {
		t.Errorf("a policy with no shell_reader (off) was refused: %v", err)
	}
}

func strictShellCall(command string) ToolCall {
	return ToolCall{Ns: "health", Tool: "bash", Cwd: "/work", ToolInput: map[string]any{"command": command}}
}

// A row says what the strict reader made of the line beside what today's rails decided, and carries no argument.
func TestAShadowDecisionCarriesWhatTheStrictReaderWouldDo(t *testing.T) {
	p := shippedPolicy(t)
	for _, c := range []struct{ line, strict, reason string }{
		{`ls -la`, "pass", ""},
		{`git status && git log --oneline -3`, "pass", ""},
		{`git pull origin "$b"`, "bounce", "computed-word:git pull"},
		{`$prog x`, "bounce", "computed-name"},
		{`gh issue view 12`, "ask", "unknown-program:gh"},
		{`find . -delete`, "ask", "exec-option:find -delete"},
		{`sort --colour=hunter2 f`, "ask", "unknown-option:sort --colour"},
	} {
		d := p.Decide(strictShellCall(c.line)).Decision
		if d.Strict != c.strict || d.StrictReason != c.reason {
			t.Errorf("%q: strict=%q reason=%q, want %q %q", c.line, d.Strict, d.StrictReason, c.strict, c.reason)
		}
		if strings.Contains(d.StrictReason, "hunter2") || strings.Contains(d.StrictReason, "$b") {
			t.Errorf("%q: the reason carries an argument: %s", c.line, d.StrictReason)
		}
	}
	// A call that runs no command has no answer to give.
	d := p.Decide(ToolCall{Ns: "health", Tool: "web_search", ToolInput: map[string]any{"query": "weather"}}).Decision
	if d.Strict != "" || d.StrictReason != "" {
		t.Errorf("a search carries strict=%q reason=%q", d.Strict, d.StrictReason)
	}
	// Off writes nothing.
	off := shippedPolicy(t)
	off.ShellReader = ShellReaderOff
	if d := off.Decide(strictShellCall(`gh issue view 12`)).Decision; d.Strict != "" || d.StrictReason != "" {
		t.Errorf("with the key off the row carries strict=%q reason=%q", d.Strict, d.StrictReason)
	}
}

// Shadow decides nothing: every decision, rule, reason and flag is the one the same call gets with the key off.
func TestShadowChangesNoDecision(t *testing.T) {
	on, off := shippedPolicy(t), shippedPolicy(t)
	off.ShellReader = ShellReaderOff
	for _, line := range []string{
		`ls -la`, `git status`, `git pull origin "$b"`, `git push origin main`, `rm -rf x`, `rm -rf "$d"`, `curl https://x.test`, `python3 x.py`, `$prog x`, `bash -c "$l"`,
		`echo a > note.md`, `echo a > $UNSET/x`, `chroot / $SHELL -x -c reboot`, `c=-c; git clone "$c$d" core.hooksPath=./h src d`, `gh issue view 12`, `find . -delete`, `sed -i s/a/b/ f`,
		`PATH=/x ls`, `x=$(cat f); echo $((x))`, `ls )`, `eval "$l"`, `mv a b`, `git commit -m x`, `kill 12`, `cat <<EOF
hi
EOF`, strings.Repeat("a; ", 200),
	} {
		got, want := on.Decide(strictShellCall(line)).Decision, off.Decide(strictShellCall(line)).Decision
		got.Strict, got.StrictReason = "", ""
		if got.Decision != want.Decision || got.Rule != want.Rule || got.Reason != want.Reason || got.Mutating != want.Mutating || got.Host != want.Host ||
			got.Path != want.Path || got.Parked != want.Parked || got.WouldAsk != want.WouldAsk {
			t.Errorf("%q: shadow answered %+v, off answered %+v", line, got, want)
		}
	}
}

// The row's reason is a name the line chose, so it is read the way the digest is before it is written: a word with a provider key's shape never reaches the row, whatever the
// reader's own name check let through.
func TestTheStrictReasonCarriesNoSecretShapedWord(t *testing.T) {
	p := shippedPolicy(t)
	for _, c := range []struct{ line, reason string }{
		{`xoxb-1234-5678-abcdefgh x`, "unknown-program:other"},
		{`sk-aaaaaaaaaaaaaaaaaaaa x`, "unknown-program:other"},
		{`git sk_live_aaaaaaaaaaaaaaaaaaaa x`, "unknown-program:git"},
		{`sort --ghp_aaaaaaaaaaaaaaaaaaaa f`, "unknown-option:sort"},
		{`gh issue view 12`, "unknown-program:gh"},
	} {
		d := p.Decide(strictShellCall(c.line)).Decision
		if d.StrictReason != c.reason {
			t.Errorf("%q: reason %q, want %q", c.line, d.StrictReason, c.reason)
		}
	}
}
