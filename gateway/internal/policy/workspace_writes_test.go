package policy

import (
	"os"
	"path/filepath"
	"strings"
	"testing"
)

// THE AGENT'S OWN FOLDER IS INSIDE THE RUN'S ROOTS, FOR EVERY WRITE VERB ALIKE.
//
// `cat > /workspace/x` asked ("outside the memory namespace root")
// while `touch /workspace/x` did not, because the sentinel's roots were the brain and the data
// scratch and `touch` was no verb the reader knew. /workspace is the runner's own tmpfs: a file
// there is neither the owner's nor a note, so it needs no grant, and every verb gets the same
// answer. The same verbs outside it still ask, and a spelling that only LOOKS like it is under
// /workspace (a `..`, a link out, a sibling prefix) is outside.

// workspacePolicy is the shipped policy with the run's brain at a temp path, so the irreversible
// list the owner ships is the one asked.
func workspacePolicy(t *testing.T) *Policy {
	t.Helper()
	p, err := LoadPolicy(shippedPolicyPath)
	if err != nil {
		t.Fatal(err)
	}
	p.Namespaces = map[string]NamespacePolicy{"work": {BrainRoot: filepath.Join(t.TempDir(), "work")}}
	return p
}

func decideShell(t *testing.T, p *Policy, cwd, cmd string) Decision {
	t.Helper()
	return p.Authorize(shellCall(cwd, "t-ws", "s-ws", cmd))
}

func TestEveryWriteVerbIntoTheWorkspaceNeedsNoGrant(t *testing.T) {
	freshScope(t)
	t.Setenv("OPENASSIST_WORKSPACE", "")
	p := workspacePolicy(t)
	for _, cmd := range []string{
		"echo hi > /workspace/x",
		"echo hi >> /workspace/x",
		"echo hi >| /workspace/x",
		"echo hi &> /workspace/x",
		"echo hi | tee /workspace/x",
		"echo hi | tee -a /workspace/x",
		"touch /workspace/x",
		"touch -a /workspace/x /workspace/y",
		"mkdir /workspace/d",
		"mkdir -p /workspace/d/e",
		"cp /workspace/a /workspace/b",
		"cat > /workspace/x <<'EOF'\nhi\nEOF",
		"dd if=/dev/zero of=/workspace/x bs=1 count=1",
		// A relative spelling lands where the shell's cwd is.
		"touch x", "mkdir d", "echo hi > x", "cp a b",
		"touch ./sub/../x",
	} {
		got := decideShell(t, p, "/workspace", cmd)
		if got.Rule == RuleOutsideNeedsGrant || got.Rule == RulePathOutsideNamespace {
			t.Errorf("%q asked as outside every root (%s: %s); /workspace is the run's own scratch", cmd, got.Rule, got.Reason)
		}
	}
}

// `mv` is on the owner's irreversible list (it overwrites with no road back), so it still waits for
// a tap in /workspace; what must not differ from the other verbs is the NAME of the question.
func TestMvIntoTheWorkspaceAsksAsIrreversibleNotAsOutside(t *testing.T) {
	freshScope(t)
	t.Setenv("OPENASSIST_WORKSPACE", "")
	p := workspacePolicy(t)
	got := decideShell(t, p, "/workspace", "mv /workspace/a /workspace/b")
	if got.Decision != DecisionNeedApproval || got.Rule != RuleNeedsApproval {
		t.Fatalf("mv inside /workspace answered %s/%s; want the owner's irreversible hold (%s)", got.Decision, got.Rule, RuleNeedsApproval)
	}
}

func TestTheSameVerbsOutsideTheWorkspaceStillAsk(t *testing.T) {
	freshScope(t)
	t.Setenv("OPENASSIST_WORKSPACE", "")
	p := workspacePolicy(t)
	outside := filepath.Join(t.TempDir(), "out")
	for _, cmd := range []string{
		"echo hi > " + outside,
		"echo hi >> " + outside,
		"echo hi | tee " + outside,
		"touch " + outside,
		"mkdir " + outside,
		"mkdir -p " + outside + "/a/b",
		"cp /workspace/a " + outside,
		"mv /workspace/a " + outside,
		"cat > " + outside + " <<'EOF'\nhi\nEOF",
		// One target in, one out: the line asks for the one that is out.
		"touch /workspace/x " + outside,
		"cp /workspace/a /workspace/b " + outside,
	} {
		got := decideShell(t, p, "/workspace", cmd)
		if got.Decision != DecisionNeedApproval || got.Rule != RuleOutsideNeedsGrant {
			t.Errorf("%q answered %s/%s; a write outside every root asks as %s", cmd, got.Decision, got.Rule, RuleOutsideNeedsGrant)
		}
	}
}

// A spelling that only reads as /workspace is not it.
func TestASpellingThatLeavesTheWorkspaceStillAsks(t *testing.T) {
	freshScope(t)
	t.Setenv("OPENASSIST_WORKSPACE", "")
	p := workspacePolicy(t)
	for _, cmd := range []string{
		"echo hi > /workspace/../etc/x",
		"touch /workspace/../etc/x",
		"mkdir /workspace/a/../../etc/x",
		"echo hi | tee /workspace/../etc/x",
		"cp a /workspace/../etc/x",
		// A sibling that shares the string prefix.
		"touch /workspace-other/x",
		"echo hi > /workspacex",
		"mkdir /workspace2/d",
		// Relative, from a cwd inside /workspace.
		"touch ../x",
		"echo hi > ../../etc/x",
		// A home or a variable the gateway cannot name is not a path under /workspace.
		"touch ~/x",
		"touch $UNSET_BY_THE_TEST/x",
	} {
		got := decideShell(t, p, "/workspace", cmd)
		if got.Decision == DecisionAllow || got.Rule == RuleAllowed {
			t.Errorf("%q was allowed (%s); it leaves /workspace", cmd, got.Rule)
		}
		if strings.HasPrefix(cmd, "echo hi > /workspace/../etc") || strings.HasPrefix(cmd, "touch /workspace/../etc") {
			if got.Rule != RuleOutsideNeedsGrant {
				t.Errorf("%q answered %s/%s; want %s", cmd, got.Decision, got.Rule, RuleOutsideNeedsGrant)
			}
		}
	}
}

// A RELATIVE DESTINATION IS MEASURED AGAINST THE SHELL'S cwd, NOT AGAINST THE DIRECTORY A `cd` ON THE LINE MOVED TO.
//
// The gateway joins `echo x > note.md` to the call's cwd, the workspace. A line that first changes directory
// writes elsewhere, so with the workspace a root, `cd ~ && echo payload >> .zshrc` would be read as a write into
// scratch and run with no card, past the safe-write rail, the policy-file rail and `MachineWriteDenies`, which
// refuse the absolute spelling. A line that moves the shell by any spelling but a literal move below the cwd names no
// relative destination: it stays unnameable, and unnameable asks. The move is below.
func TestARelativeWriteAfterAChangeOfDirectoryAsksWhereverTheChangeWent(t *testing.T) {
	freshScope(t)
	t.Setenv("OPENASSIST_WORKSPACE", "")
	t.Setenv("HOME", t.TempDir())
	p := workspacePolicy(t)
	brain := p.Namespaces["work"].BrainRoot
	policyDir := t.TempDir()
	p.Sources = []string{filepath.Join(policyDir, "policy.json")}

	for _, cmd := range []string{
		// The four probes.
		"cd ~ && echo payload >> .zshrc",
		"cd " + brain + " && echo junk > note.md",
		"cd /opt/homebrew/bin && echo payload > git",
		"cd " + policyDir + " && echo {} > policy.json",
		// Every spelling that moves the shell.
		"cd /etc\necho hi > x",
		"cd /etc; echo hi > x",
		"pushd /etc; echo hi > x",
		"pushd /etc >/dev/null && touch x; popd",
		"builtin cd /etc && echo hi > x",
		"command cd /etc && echo hi > x",
		"chdir /etc && echo hi > x",
		"cd /etc && touch x",
		"cd /etc && mkdir d",
		"cd /run/openassist && ln -sf x runner.sock",
		"(cd /etc; echo hi > x)",
		"{ cd /etc; echo hi > x; }",
		"if cd /etc; then echo hi > x; fi",
		"bash -c 'cd /etc && echo hi > x'",
		"echo hi > x; cd /etc",
		"f() { echo hi > x; }; cd /etc; f",
		// A move that leaves the workspace by climbing, by a computed word, or after a move below it.
		"cd .. && echo hi > x",
		"cd sub/../.. && touch x",
		"cd $D && touch x",
		"cd sub && cd /etc && touch x",
		"cd sub && touch ../../etc/x",
		// A wrapper that moves the program it runs.
		"env -C /etc tee x",
		"env -C/etc touch x",
		"env -iC /etc touch x",
		"env --chdir=/etc touch x",
		"env --chdir /etc touch x",
		"env --chd=/etc touch x",
		"/usr/bin/env -C /etc touch x",
		"sudo -D /etc touch x",
		"sudo --chdir=/etc touch x",
		// The destination a writer's own option names.
		"cp --target-directory=/etc a",
		"cp --target-directory /etc a",
		"cp --t=/etc a",
		"cp -t /etc a",
		"cp -t/etc a",
		"cp -at/etc a",
		"cp \"--target-directory=/etc\" a",
		"cp '-t/etc' a",
		"mv -t /etc a",
		"mv --target-directory=/etc a",
		"install -t/etc a",
		"install --target-directory=/etc a",
		"ln -s --target-directory=/etc a",
		"ln -st /etc a",
	} {
		got := decideShell(t, p, "/workspace", cmd)
		if got.Decision == DecisionAllow {
			t.Errorf("%q was allowed (%s); the write lands outside /workspace", cmd, got.Rule)
		}
	}
	// A destination the option names that is the workspace itself is still scratch.
	for _, cmd := range []string{
		"cp --target-directory=/workspace/d a",
		"cp -t /workspace/d a",
		"cp -t/workspace/d /workspace/a",
		"cd /workspace/sub && echo hi > /workspace/x",
		"cd /workspace/sub && touch /workspace/a /workspace/b",
		// A move below the call's directory places a relative destination in every directory the line may be in.
		"cd /workspace/sub && echo hi > x",
		"cd sub && mkdir -p notes",
		"cd sub && touch a",
	} {
		got := decideShell(t, p, "/workspace", cmd)
		if got.Rule == RuleOutsideNeedsGrant || got.Rule == RulePathOutsideNamespace {
			t.Errorf("%q asked as outside (%s) though every destination is named inside /workspace", cmd, got.Reason)
		}
	}
	// A name that only contains a directory command is no change of directory.
	for _, cmd := range []string{"echo cdrom > x", "touch cd.txt", "cp a /workspace/cd", "git log --format=%cd > x"} {
		got := decideShell(t, p, "/workspace", cmd)
		if got.Rule == RuleOutsideNeedsGrant || got.Rule == RulePathOutsideNamespace || got.Rule == RuleEffectNotUnderstood {
			t.Errorf("%q asked (%s); nothing on the line moves the shell", cmd, got.Rule)
		}
	}
}

// A link inside the folder that points out of it is out of it: the answer is where the bytes land.
// The workspace is moved to a temp dir through the same variable the runner reads, so the link is real.
func TestALinkOutOfTheWorkspaceStillAsksAndALinkWithinItDoesNot(t *testing.T) {
	freshScope(t)
	ws := t.TempDir()
	if resolved, err := filepath.EvalSymlinks(ws); err == nil {
		ws = resolved
	}
	t.Setenv("OPENASSIST_WORKSPACE", ws)
	elsewhere := t.TempDir()
	if err := os.Symlink(elsewhere, filepath.Join(ws, "out")); err != nil {
		t.Fatal(err)
	}
	if err := os.MkdirAll(filepath.Join(ws, "real"), 0o755); err != nil {
		t.Fatal(err)
	}
	if err := os.Symlink(filepath.Join(ws, "real"), filepath.Join(ws, "in")); err != nil {
		t.Fatal(err)
	}
	p := workspacePolicy(t)

	for _, cmd := range []string{
		"echo hi > out/x", "touch out/x", "mkdir out/d", "echo hi | tee out/x", "cp /dev/null out/x",
		"echo hi > " + ws + "/out/x", "touch " + ws + "/out/deeper/x",
	} {
		got := decideShell(t, p, ws, cmd)
		if got.Decision != DecisionNeedApproval || got.Rule != RuleOutsideNeedsGrant {
			t.Errorf("%q through a link out of the workspace answered %s/%s; want %s", cmd, got.Decision, got.Rule, RuleOutsideNeedsGrant)
		}
	}
	for _, cmd := range []string{"echo hi > in/x", "touch in/x", "mkdir in/d"} {
		got := decideShell(t, p, ws, cmd)
		if got.Rule == RuleOutsideNeedsGrant || got.Rule == RulePathOutsideNamespace {
			t.Errorf("%q through a link that stays in the workspace asked as outside (%s)", cmd, got.Rule)
		}
	}
}

// The workspace root is where the runner's variable says, /workspace when it says nothing.
func TestTheWorkspaceFollowsTheRunnersVariable(t *testing.T) {
	freshScope(t)
	ws := t.TempDir()
	t.Setenv("OPENASSIST_WORKSPACE", ws)
	p := workspacePolicy(t)
	if got := decideShell(t, p, ws, "touch x"); got.Rule == RuleOutsideNeedsGrant {
		t.Errorf("a write in the configured workspace asked: %s", got.Reason)
	}
	// /workspace is then an ordinary directory like any other.
	if got := decideShell(t, p, ws, "touch /workspace/x"); got.Rule != RuleOutsideNeedsGrant {
		t.Errorf("with the workspace moved, /workspace answered %s/%s; want %s", got.Decision, got.Rule, RuleOutsideNeedsGrant)
	}
}
