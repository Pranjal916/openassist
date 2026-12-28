package policy

import (
	"path/filepath"
	"testing"
)

// The never-self-write rail guards the gateway's own policy files, and it compared the
// shell's write target against the (absolute, cleaned) Sources by equality. A ~ or $HOME
// spelling of the same file used to slip it: WriteTargets joined `~/cfg/policy.json` onto
// cwd instead of expanding the ~, so the candidate never equalled the guarded absolute path
// and a bare overwrite of the policy file read as writing nowhere in particular. With the
// expansion in place the spellings resolve to the same absolute path the loader stored.
func TestATildeSpelledWriteToThePolicyFileIsCaught(t *testing.T) {
	// Pinned rather than read off the machine: HOME is the name a child is given, so it is
	// what the shell's ~ and $HOME expansion is defined against on both sides.
	const home = "/Users/owner"
	t.Setenv("HOME", home)
	source := filepath.Join(home, "cfg", "policy.json") // as load.go stores it: absolute, clean
	p := &Policy{Sources: []string{source}}

	for _, cmd := range []string{
		`echo {} > ~/cfg/policy.json`,
		`echo {} > $HOME/cfg/policy.json`,
		`sh -c "echo {} > ~/cfg/policy.json"`,
	} {
		c := ToolCall{Tool: "Bash", Cwd: "/tmp/scratch",
			ToolInput: map[string]any{"command": cmd}}
		if got, ok := writesPolicy(c, p, p.effectsOf(c)); !ok {
			t.Errorf("a ~/$HOME-spelled overwrite of the policy file slipped the self-write rail: %q", cmd)
		} else if got != source {
			t.Errorf("caught it but reported %q, not the resolved source %q: %q", got, source, cmd)
		}
	}

	// A write to a neighbouring file is not a write to the policy — expansion must not turn
	// the equality check into a prefix one.
	c := ToolCall{Tool: "Bash", Cwd: "/tmp/scratch",
		ToolInput: map[string]any{"command": `echo x > ~/cfg/other.json`}}
	if got, ok := writesPolicy(c, p, p.effectsOf(c)); ok {
		t.Errorf("a write to a neighbour of the policy file was flagged as self-write: %q", got)
	}
}

// A line the shell parser refuses is read as written, so one that names the policy file is refused like any other write to it instead of reaching the hold the owner can tap through.
func TestAnUnreadableLineThatNamesThePolicyFileIsStillTheSelfWriteRail(t *testing.T) {
	source := filepath.Join(t.TempDir(), "cfg", "policy.json")
	p := &Policy{Sources: []string{source}}
	for _, cmd := range []string{
		"echo 'never closed > " + source,
		"echo a\\\r\n> " + source,
		"echo a\x00b > " + source,
		"arr=(a)#x; echo {} > " + source,
		"echo $(ls > " + source,
	} {
		c := ToolCall{Tool: "Bash", Cwd: "/tmp/scratch", ToolInput: map[string]any{"command": cmd}}
		if got, ok := writesPolicy(c, p, p.effectsOf(c)); !ok || got != source {
			t.Errorf("an unreadable line that names the policy file slipped the self-write rail (%q, %v): %q", got, ok, cmd)
		}
	}
	// One that names nothing guarded is no write to the policy file: the hold answers it.
	c := ToolCall{Tool: "Bash", Cwd: "/tmp/scratch", ToolInput: map[string]any{"command": "echo 'never closed > notes.md"}}
	if got, ok := writesPolicy(c, p, p.effectsOf(c)); ok {
		t.Errorf("an unreadable line that names no guarded file was refused as a write to %q", got)
	}
}

// bash brace-expands a redirection's target, so `polic{y..y}.json` opens policy.json: the rail compares the expanded file.
func TestABraceSpelledWriteToThePolicyFileIsCaught(t *testing.T) {
	dir := filepath.Join(t.TempDir(), "cfg")
	source := filepath.Join(dir, "policy.json")
	p := &Policy{Sources: []string{source}}
	for _, cmd := range []string{
		"echo {} > " + dir + "/polic{y..y}.json",
		"echo {} >> " + dir + "/{policy,x}.json",
		"echo {} > " + dir + "/{a..a}/../policy.json",
		"sh -c 'echo {} > " + dir + "/polic{y..y}.json'",
	} {
		c := ToolCall{Tool: "Bash", Cwd: "/tmp/scratch", ToolInput: map[string]any{"command": cmd}}
		if got, ok := writesPolicy(c, p, p.effectsOf(c)); !ok || got != source {
			t.Errorf("a brace-spelled write to the policy file slipped the self-write rail (%q, %v): %q", got, ok, cmd)
		}
	}
	c := ToolCall{Tool: "Bash", Cwd: "/tmp/scratch", ToolInput: map[string]any{"command": "echo {} > " + dir + "/other{1..1}.json"}}
	if got, ok := writesPolicy(c, p, p.effectsOf(c)); ok {
		t.Errorf("a brace-spelled write to a neighbour was flagged as self-write: %q", got)
	}
}

// A glob names the files it expands to: `echo x > cfg/pol*.json`, `tee cfg/polic?.json` and `cp x cfg/pol*.json` overwrote cfg/policy.json in real bash, and the rail compared the literal.
// The target is matched as a pattern against the guarded files, as NamesPath reads a word on the other side.
func TestAGlobWriteTargetThatMatchesThePolicyFileIsCaught(t *testing.T) {
	dir := filepath.Join(t.TempDir(), "cfg")
	source := filepath.Join(dir, "policy.json")
	p := &Policy{Sources: []string{source}}
	for _, cmd := range []string{
		"echo x > " + dir + "/pol*.json", "echo x > " + dir + "/polic?.json", "echo x > " + dir + "/polic[y].json", "echo x | tee " + dir + "/pol*.json", "cp x " + dir + "/pol*.json",
		"echo x >> " + dir + "/*.json", "echo x > " + dir + "/polic[!x].json", "tee " + dir + "/[!q]olicy.json", "echo x > " + dir + "/p[!a-n]licy.json", "echo x > " + dir + "/polic[[:lower:]].json", "echo x > " + dir + "/polic[]y].json", "tee " + dir + "/[![:digit:]]olicy.json", "echo x > " + dir + "/policy.js?n", "echo x > " + dir + "/p[a-z]licy.json", "tee " + dir + "/{p,q}olicy.json", "echo 'unclosed > " + dir + "/pol*.json",
		"mv x " + dir + "/policy.*", "install x " + dir + "/policy.j*",
	} {
		c := ToolCall{Tool: "Bash", Cwd: "/tmp/scratch", ToolInput: map[string]any{"command": cmd}}
		if got, ok := writesPolicy(c, p, p.effectsOf(c)); !ok || got != source {
			t.Errorf("a glob write that matches the policy file slipped the self-write rail (%q, %v): %q", got, ok, cmd)
		}
	}
	for _, cmd := range []string{
		"echo x > " + dir + "/other*.json", "echo x > " + dir + "/*.txt", "tee /elsewhere/pol*.json", "cp x " + dir + "/p*.md", "echo x > " + dir + "/polic?.jso", "echo x > " + dir + "/polic[!y].json", "echo x > " + dir + "/[!p]olicy.json", "echo x > " + dir + "/polic[[:upper:]].json", "echo x > " + dir + "/polic[]x].json", "echo x > " + dir + "/policy.json.bak*",
	} {
		c := ToolCall{Tool: "Bash", Cwd: "/tmp/scratch", ToolInput: map[string]any{"command": cmd}}
		if got, ok := writesPolicy(c, p, p.effectsOf(c)); ok {
			t.Errorf("a glob write that matches no guarded file was flagged as self-write (%q): %q", got, cmd)
		}
	}
}
