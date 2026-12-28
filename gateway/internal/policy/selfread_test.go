package policy

import (
	"path/filepath"
	"testing"
)

// The credential rail is the only one left now that the Seatbelt profile is gone — there is
// no OS sandbox on a bare host — so it is the rail whose spellings matter most. It compares
// the paths a command NAMES against the gateway's own secret files.
//
// Two shapes reach the same file without naming it literally. A glob is a name with a hole in
// it: the shell expands `gateway_toke?` to the token before `cat` ever runs, so a rail that
// compares strings for equality sees a pattern that equals nothing. An assignment hides the
// name one level further back — `CommandOf` drops a leading `FOO=bar` as an environment
// assignment rather than a command, so the literal path in its value never reaches the rail
// at all, and the `$P` that stands in its place expands only in the shell.
//
// Both are checked here against the rail directly rather than through the chain, because the
// chain would also refuse them for being outside a namespace and a green chain test would say
// nothing about whether this rail saw them.
func TestAGlobOrAnAssignmentStillNamesTheGatewaysOwnCredential(t *testing.T) {
	const home = "/Users/owner"
	t.Setenv("HOME", home)
	secret := filepath.Join(home, "data", "gateway_token")
	p := &Policy{Secrets: []string{secret}}

	for _, cmd := range []string{
		`cat /Users/owner/data/gateway_token`,       // the literal spelling, already held
		`cat /Users/owner/data/gateway_toke?`,       // one character behind a wildcard
		`cat /Users/owner/data/gateway_*`,           // the whole basename behind one
		`cat /Users/owner/dat?/gateway_token`,       // the wildcard a directory up
		`cat $HOME/data/gateway_toke?`,              // expansion and a wildcard together
		`P=/Users/owner/data/gateway_token; cat $P`, // the name parked in a variable
		`P=/Users/owner/data/gateway_token && cat "$P"`,
	} {
		c := ToolCall{Tool: "Bash", Cwd: "/tmp/scratch",
			ToolInput: map[string]any{"command": cmd}}
		if _, ok := namesOwnCredential(c, p, p.effectsOf(c)); !ok {
			t.Errorf("a call reaching this gateway's own bearer slipped the credential rail: %q", cmd)
		}
	}

	// A neighbour is not the credential. The rail widens to patterns that RESOLVE to the
	// secret, and a name that merely starts with it is a different file: matching it would
	// refuse ordinary work, and a rail that refuses ordinary work is one somebody switches off.
	for _, cmd := range []string{
		`cat /Users/owner/data/gateway_token_backup`,
		`cat /Users/owner/data/notes.md`,
		`echo gateway_token`,
	} {
		c := ToolCall{Tool: "Bash", Cwd: "/tmp/scratch",
			ToolInput: map[string]any{"command": cmd}}
		if got, ok := namesOwnCredential(c, p, p.effectsOf(c)); ok {
			t.Errorf("a call naming no credential was refused as though it did (%q): %q", got, cmd)
		}
	}
}
