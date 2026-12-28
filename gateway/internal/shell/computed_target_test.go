package shell

import (
	"strings"
	"testing"
)

// The destination twin of the computed-command-NAME pause. A write whose target the gateway
// cannot resolve — an unknown variable, a ~otheruser, a command substitution — could name any
// file (a brain note, this gateway's own policy), so it pauses for a human. The bug this
// closes: `echo poison > ${UNSET}$HOME/brains/note.md` resolves in the REAL shell (the unset
// var empties, $HOME expands) to a brain note, while a literal-preserving expansion left it a
// nowhere-path that matched no root and flowed UNPAUSED — a fail-OPEN against this module's
// own "runs out of certainty → fails closed" contract. Asserted with NO patterns, so it is
// the computed-target rule doing the work, not a `>` in the pattern list.
func TestAComputedWriteTargetPausesEvenWithNoPatterns(t *testing.T) {
	t.Setenv("HOME", "/Users/owner")
	t.Setenv("TMPDIR", "/private/tmp/scratch")
	// A variable THIS process carries and a child will not, which is the case below that
	// the allowlist in `childenv` makes unresolvable.
	t.Setenv("OPENASSIST_CT_UNSHARED", "/Users/owner")

	paused := []string{
		`echo poison > ${OPENASSIST_CT_ABSENT}$HOME/brains/personal/note.md`, // the walkaround
		`echo x > $OPENASSIST_CT_ABSENT/note.md`,                             // a variable nothing carries
		`echo x > $OPENASSIST_CT_UNSHARED/note.md`,                           // one the gateway has and the child will not
		`cp a.md ${OPENASSIST_CT_ABSENT}/note.md`,                            // a file-writer's computed destination
		`echo x > $(getpath)/note.md`,                                        // command substitution as the target
		`echo x > ~otheruser/brains/note.md`,                                 // a home directory the gateway cannot resolve
	}
	for _, cmd := range paused {
		if !IsIrreversible(cmd, nil) {
			t.Errorf("a computed write target did NOT pause: %q", cmd)
		}
	}

	notPaused := []string{
		`echo x > $TMPDIR/scratch.md`,       // a variable the child will carry is not computed
		`echo x > $HOME/scratch.md`,         // likewise
		`echo x > out.txt`,                  // a plain relative target
		`echo x > /tmp/x.md`,                // a plain absolute target
		`cat $OPENASSIST_CT_ABSENT/note.md`, // reading with an unknown var is not a write
	}
	for _, cmd := range notPaused {
		if IsIrreversible(cmd, nil) {
			t.Errorf("paused a target it could resolve (or a non-write): %q", cmd)
		}
	}
}

// THE GATEWAY'S OWN ENVIRONMENT IS NOT THE CHILD'S, AND A PREDICTION MADE FROM IT IS WRONG
// TWICE.
//
// Wrong about the file: the child expands an unset variable to nothing and writes somewhere
// else entirely, so the path shown on the approval card is one that was never touched. And
// wrong about what it says: the resolved path goes into the audit record, so this gateway's
// value for the variable — an agent socket, a key, its own token file — is written to the
// log in the shape of a filename.
func TestAWriteTargetIsNotResolvedFromThisProcessesOwnSecrets(t *testing.T) {
	const secret = "/private/tmp/agent-sock-9d2f41"
	t.Setenv("SSH_AUTH_SOCK", secret)
	t.Setenv("HOME", "/Users/owner")

	for _, cmd := range []string{
		`echo x > $SSH_AUTH_SOCK`,
		`echo x > ${SSH_AUTH_SOCK}/note.md`,
	} {
		for _, target := range WriteTargets(cmd, "/private/tmp/work") {
			if strings.Contains(target, secret) {
				t.Errorf("%q resolved to %q using this process's own environment. The child "+
					"will not carry that variable, so it writes elsewhere — and the value is "+
					"now in the record as a path.", cmd, target)
			}
		}
	}
}
