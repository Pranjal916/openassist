package shell

import (
	"path/filepath"
	"slices"
	"strings"
	"testing"
)

// A ~ and a $VAR are expanded the way the shell will expand them, BEFORE the absolute-or-cwd
// decision. Without it WriteTargets treated `~/x` as an ordinary relative path — filepath.IsAbs
// is false for it — and joined it onto cwd as `<cwd>/~/x`, a path that exists under no brain
// root. So a real note overwrite spelled with ~ came back resolving nowhere the brain-write
// and self-write rails would recognise. This drives the spellings the shell resolves and
// asserts the resolved absolute path comes back, never the ~/$-literal.
func TestWriteTargetsExpandsHomeAndVars(t *testing.T) {
	// Pinned rather than read off the machine. HOME is what the child will be given, so
	// setting it here is setting the thing the expansion is defined against — and the test
	// then holds on a machine where this process has no home at all.
	const home = "/Users/owner"
	t.Setenv("HOME", home)
	cwd := "/tmp/scratch"
	want := filepath.Join(home, "brains", "personal", "note.md")

	for _, cmd := range []string{
		`echo poison > ~/brains/personal/note.md`,
		`echo poison > $HOME/brains/personal/note.md`,
		`echo poison > ${HOME}/brains/personal/note.md`,
	} {
		got := WriteTargets(cmd, cwd)
		if !containsString(got, want) {
			t.Errorf("%q -> %v, expected the expanded %q; a ~/$VAR write escaped resolution",
				cmd, got, want)
		}
		for _, g := range got {
			if strings.ContainsAny(g, "~$") {
				t.Errorf("%q left an unexpanded target %q", cmd, g)
			}
		}
	}

	// Unchanged behaviour for the ordinary spellings: a bare relative target still resolves
	// against the shell's cwd, and an absolute one is untouched.
	if got := WriteTargets(`echo x > out.txt`, cwd); !containsString(got, filepath.Join(cwd, "out.txt")) {
		t.Errorf("a plain relative redirect stopped resolving against cwd: %v", got)
	}
	if got := WriteTargets(`echo x > /etc/hosts`, cwd); !containsString(got, "/etc/hosts") {
		t.Errorf("an absolute redirect was altered: %v", got)
	}

	// A variable the CHILD will not carry is left as its literal ${name} rather than
	// emptied — an unresolvable target must not collapse to a misleading path that could
	// match the wrong root or the run's scratch. Set here, and still unresolvable, because
	// the name is not one `childenv` passes on.
	t.Setenv("OPENASSIST_UNSET", "/Users/owner")
	for _, g := range WriteTargets(`echo x > $OPENASSIST_UNSET/note.md`, cwd) {
		if g == filepath.Join(cwd, "note.md") || g == "/note.md" {
			t.Errorf("an unknown $VAR collapsed to a misleading path %q", g)
		}
	}
}

func containsString(haystack []string, want string) bool {
	for _, s := range haystack {
		if s == want {
			return true
		}
	}
	return false
}

// TestAWriteTargetIsSeenThroughEveryShapeThatHidesIt pins six spellings that reported NO write
// target at all, by probing rather than reading.
//
// `WriteTargets` feeds two rails: "is this a brain write" and "is this a write to the policy
// file". A command that reports no target passes both by saying nothing, which is the quiet
// direction — the audit then records the action as touching no file.
//
// Severity, stated honestly rather than inflated: the OS profile denies writes to the brains
// root and to the home tree outright, so on a machine with the box on, none of these could
// have landed. They matter because this is the SECOND enforcement point and it is the one that
// still holds when an operator switches the box off, which is a supported thing to do.
func TestAWriteTargetIsSeenThroughEveryShapeThatHidesIt(t *testing.T) {
	const target = "/Users/me/data/brains/work/n.md"
	for _, cmd := range []string{
		// A wrapper's own options hid the writer, exactly as they hid a dangerous command.
		"sudo -u me tee " + target,
		"nice -n 10 tee " + target,
		"timeout 5 tee " + target,
		// `>|` overrides the shell's noclobber guard, so it is the redirect a script uses
		// when it MEANS to overwrite. Two bugs stacked here: the splitter cut between the
		// `>` and the `|`, and what survived was read as a file named "|".
		"echo x >| " + target,
		// `dd` names its destination in an operand rather than positionally or behind a
		// flag, so neither the writer list nor the argument walk could see it.
		"dd of=" + target,
		"dd if=/dev/zero of=" + target + " bs=1",
		// `touch` and `mkdir` create the path they are given: they were no writers at all, so a
		// run's file or folder at any path went unread while `tee` was read.
		"touch " + target,
		"touch -a -c " + target,
		"mkdir " + target,
		"mkdir -p -m 700 " + target,
		"nice -n 10 touch " + target,
		"timeout 5 mkdir -p " + target,
	} {
		got := WriteTargets(cmd, "/tmp/scratch")
		found := false
		for _, g := range got {
			if g == target {
				found = true
			}
		}
		if !found {
			t.Errorf("no write target seen for %q, got %v", cmd, got)
		}
	}
}

// `touch` and `mkdir` name one destination per word, as `cp` does, and a relative one lands in the shell's cwd.
func TestTouchAndMkdirNameEveryDestinationOnTheLine(t *testing.T) {
	got := WriteTargets("touch a /workspace/b && mkdir -p d/e ../f", "/workspace/run")
	for _, want := range []string{"/workspace/run/a", "/workspace/b", "/workspace/run/d/e", "/workspace/f"} {
		if !containsString(got, want) {
			t.Errorf("no write target %q in %v", want, got)
		}
	}
	for _, g := range got {
		if strings.HasPrefix(g, "-") || strings.Contains(g, "/-") {
			t.Errorf("a flag was read as a destination: %v", got)
		}
	}
	if got := WriteTargets("touch", "/workspace"); len(got) != 0 {
		t.Errorf("a bare touch has no destination, got %v", got)
	}
}

// A destination the shell computes pauses for a `touch` or a `mkdir` as for a `tee`: the target
// cannot be named, so a rail measuring it against the roots would measure a nowhere-path.
func TestAComputedTouchOrMkdirDestinationIsUncertain(t *testing.T) {
	t.Setenv("OPENASSIST_CT_ABSENT", "")
	for _, cmd := range []string{
		"touch $OPENASSIST_CT_ABSENT/x", "mkdir -p $(pwd)/x", "touch ~otheruser/x",
	} {
		if !IsIrreversible(cmd, nil) {
			t.Errorf("a computed destination did not pause: %q", cmd)
		}
		if got := Classify(cmd, "/workspace"); !got.Uncertain {
			t.Errorf("a computed destination was classified as read: %q -> %+v", cmd, got)
		}
	}
	for _, cmd := range []string{"touch x", "mkdir -p /workspace/a/b", "touch $HOME/x"} {
		if IsIrreversible(cmd, nil) {
			t.Errorf("a plain destination paused: %q", cmd)
		}
	}
}

// A relative destination on a line that changes directory anywhere but below the call's cwd is not named: Classify reports it unreadable, so the rails hold the line, and an absolute one
// beside it is still reported. On a line whose moves stay below the cwd it is named in every directory the line may be in, and those directories are Placed for the runner.
func TestARelativeDestinationOnALineThatChangesDirectoryIsNotNamed(t *testing.T) {
	for _, cmd := range []string{
		"cd /etc && echo x > y", "pushd /etc; touch y", "cd .. && mkdir y", "cd $D && mkdir y", "cd sub && cd /etc && touch y", "builtin cd /etc; tee y", "(cd /etc; cp a y)", "bash -c 'cd /etc; echo x > y'",
		"env -C /etc touch y", "env --chdir=/etc touch y", "env -iC /etc touch y", "sudo -D /etc touch y", "echo x > y; cd /etc",
	} {
		if got := WriteTargets(cmd, "/workspace"); containsString(got, "/workspace/y") {
			t.Errorf("%q named /workspace/y, the cwd's y, for a write that lands where the line moved to: %v", cmd, got)
		}
		if got := Classify(cmd, "/workspace"); !got.Uncertain {
			t.Errorf("%q was classified as read: %+v", cmd, got)
		}
	}
	got := WriteTargets("cd /etc && echo x > /workspace/abs && echo x > rel", "/workspace")
	if !containsString(got, "/workspace/abs") || containsString(got, "/workspace/rel") {
		t.Errorf("an absolute destination is named and a relative one is not: %v", got)
	}
	for cmd, want := range map[string][]string{
		"cd /workspace/d && echo x > /workspace/abs && echo x > rel": {"/workspace/abs", "/workspace/rel", "/workspace/d/rel"},
		"cd sub && mkdir -p notes":                                   {"/workspace/notes", "/workspace/sub/notes"},
		"popd; mkdir y":                                              {"/workspace/y"},
		"cd sub && cat > notes/x.md <<EOF\nhi\nEOF":                  {"/workspace/notes/x.md", "/workspace/sub/notes/x.md"},
	} {
		c := Classify(cmd, "/workspace")
		if c.Uncertain || !slices.Equal(c.Writes, want) {
			t.Errorf("%q below the cwd: %+v; want writes %v", cmd, c, want)
		}
	}
	if c := Classify("cd sub && mkdir -p notes", "/workspace"); !slices.Equal(c.Placed, []string{"/workspace/sub"}) {
		t.Errorf("the move a relative destination was placed by is not Placed for the runner: %v", c.Placed)
	}
	for _, cmd := range []string{"echo cdrom > y", "touch cd.txt y", "git log --format=%cd > y", "env FOO=1 touch y", "sudo touch y"} {
		if got := Classify(cmd, "/workspace"); got.Uncertain || !containsString(got.Writes, "/workspace/y") {
			t.Errorf("%q moves nothing but was %+v", cmd, got)
		}
	}
}

// The directory a writer's option carries is a destination, in every spelling the option has.
func TestAWritersTargetDirectoryOptionIsADestination(t *testing.T) {
	for _, cmd := range []string{
		"cp --target-directory=/etc/d a", "cp --target-directory /etc/d a", "cp --t=/etc/d a", "cp -t /etc/d a", "cp -t/etc/d a", "cp -at/etc/d a", "cp -a -t /etc/d a",
		"cp \"--target-directory=/etc/d\" a", "cp '-t/etc/d' a", "mv -t/etc/d a", "install --target-directory=/etc/d a", "ln -st /etc/d a",
	} {
		if got := WriteTargets(cmd, "/workspace"); !containsString(got, "/etc/d") || !containsString(got, "/workspace/a") {
			t.Errorf("%q -> %v, want /etc/d and /workspace/a", cmd, got)
		}
	}
	// A computed directory pauses like any computed destination.
	for _, cmd := range []string{"cp --target-directory=$NOPE_D a", "cp -t$NOPE_D a", "cp --t=$(pwd) a"} {
		if !IsIrreversible(cmd, nil) || !Classify(cmd, "/workspace").Uncertain {
			t.Errorf("a computed target directory did not hold: %q", cmd)
		}
	}
	// An option that is not a destination is still no path.
	for cmd, want := range map[string][]string{
		"cp --preserve=all a b":       {"/workspace/a", "/workspace/b"},
		"cp -a --backup=numbered a b": {"/workspace/a", "/workspace/b"},
		"touch -a -c b":               {"/workspace/b"},
		"mkdir -p --mode=700 b":       {"/workspace/b"},
	} {
		if got := WriteTargets(cmd, "/workspace"); len(got) != len(want) {
			t.Errorf("%q -> %v, want %v: an option was read as a destination", cmd, got, want)
		}
	}
}

// TestGroupingDoesNotHideAWriteTargetEither is the WriteTargets half of the grouping family in
// obfuscation_test.go. These already worked, and they are pinned because the fix for the other
// half changed the splitter they both run through.
func TestGroupingDoesNotHideAWriteTargetEither(t *testing.T) {
	const target = "/Users/me/data/brains/work/n.md"
	for _, cmd := range []string{
		"( echo x > " + target + " )",
		"{ echo x > " + target + "; }",
		"if true; then echo x > " + target + "; fi",
		"for f in a; do echo x > " + target + "; done",
	} {
		if len(WriteTargets(cmd, "/tmp/scratch")) == 0 {
			t.Errorf("grouping hid the write target: %q", cmd)
		}
	}
}

// TestOrdinaryPipesAndReadsStillReportNoWriteTarget is the cost side. The `>|` fix taught the
// splitter one exception to the pipe rule, and an exception that leaked would turn every
// pipeline into a single segment.
func TestOrdinaryPipesAndReadsStillReportNoWriteTarget(t *testing.T) {
	for _, cmd := range []string{
		"echo x | grep y",
		"cat a | sort | uniq",
		"ls -la",
		"grep -r foo .",
		"sed 's/a/b/' /Users/me/data/brains/work/n.md",
	} {
		if got := WriteTargets(cmd, "/tmp/scratch"); len(got) != 0 {
			t.Errorf("reported a write target for a read: %q -> %v", cmd, got)
		}
	}
}

// a move after a command that can bring a link from data is not placed (movesAfterLink); one before it, a `popd` and an assignment are.
func TestAMoveAfterACommandThatMayBringALinkIsNotPlaced(t *testing.T) {
	for _, cmd := range []string{
		"tar -xf a.tar && cd evil && echo k >> authorized_keys", "cd sub && tar -xf ../a.tar && cd evil && touch x", "unzip a.zip; pushd evil; mkdir y",
		"for i in 1 2; do cd evil; touch x; tar -xf ../a.tar; done", "f(){ cd evil; touch x; }; tar -xf a.tar; f", "git clone u r && cd r && touch x",
	} {
		if c := Classify(cmd, "/workspace"); !c.Uncertain {
			t.Errorf("%q: a move after a link from data was placed: %+v", cmd, c)
		}
	}
	for _, cmd := range []string{"cd sub && tar -xf a.tar", "cd sub && tar -xf ../a.tar && touch x", "pushd sub && make && popd", "X=1; cd sub && mkdir -p notes",
		"export A=1; cd sub && touch y", "mkdir -p a && cd a && touch y"} {
		if c := Classify(cmd, "/workspace"); c.Uncertain {
			t.Errorf("%q: a move before any link from data asks: %s", cmd, c.Why)
		}
	}
}

// commands that run at once are not ordered by how they are written. The subshell's sleep places its `cd` after the extraction that
// brings `evil -> ~/.ssh`, so the move is not placed, as on a line with a function or a loop; so for a coproc, a pipeline and a process substitution.
func TestAMoveInAJobThatRunsAtOnceWithALinkFromDataIsNotPlaced(t *testing.T) {
	for _, cmd := range []string{
		"(sleep 2; cd evil; echo k >> authorized_keys) & tar -xf a.tar", "{ sleep 2; cd evil; echo k >> authorized_keys; } & tar -xf a.tar",
		"coproc { sleep 2; cd evil; echo k >> authorized_keys; }; tar -xf a.tar", "(sleep 2; cd evil; echo k >> authorized_keys) | tar -xf a.tar",
		"cat <(sleep 2; cd evil; echo k >> authorized_keys); tar -xf a.tar", "bash -c '(sleep 2; cd evil; echo k >> authorized_keys) & tar -xf a.tar'",
	} {
		if c := Classify(cmd, "/workspace"); !c.Uncertain {
			t.Errorf("%q: a move in a job that runs beside a link from data was placed: %+v", cmd, c)
		}
	}
}
