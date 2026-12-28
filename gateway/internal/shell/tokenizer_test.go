package shell

import (
	"reflect"
	"slices"
	"testing"
)

// One table, three questions of one parse: how many commands the line holds (a substitution is one more), which files its redirections write, and whether it could be read at
// all. The parser is the only thing that decides what is quoted, so a row here is a claim about the shell's own reading, and every line was RUN under bash and its behaviour
// compared, rather than reasoned from the manual.
func TestTheParserAgreesWithTheShellAboutQuoting(t *testing.T) {
	cases := []struct {
		name     string
		line     string
		subs     []string
		targets  []string
		segments int
		open     bool
	}{
		{
			name:     "an apostrophe inside double quotes is an ordinary character",
			line:     `echo "it's fine $(id)"`,
			subs:     []string{"id"},
			segments: 1,
		},
		{
			name:     "a backslash is literal inside single quotes, so the quote still closes",
			line:     `echo 'x\' > out.txt`,
			targets:  []string{"out.txt"},
			segments: 1,
		},
		{
			name:     "and the command after that quote is a command",
			line:     `echo 'it\'; echo second`,
			segments: 2,
		},
		{
			name:     "a backslash does escape a dollar inside double quotes",
			line:     `echo "a\$(id)"`,
			segments: 1,
		},
		{
			name:     "single quotes suppress substitution",
			line:     `echo '$(id)'`,
			segments: 1,
		},
		{
			name:     "a comment is not a quote, whatever it contains",
			line:     `echo hi # don't`,
			segments: 1,
		},
		{
			name:     "a backtick span substitutes, inside double quotes as well as bare",
			line:     "echo `id` \"`whoami`\"",
			subs:     []string{"id", "whoami"},
			segments: 1,
		},
		{
			name: "an unterminated quote means the line does not end where it started",
			line: `echo 'never closed`,
			open: true, segments: 1,
		},
		{
			name:     "a trailing backslash with nothing after it is a character, as bash reads it",
			line:     `echo hi \`,
			segments: 1,
		},
		{
			name:     "a noclobber override is a redirect, not a pipe",
			line:     `echo x >| note.md`,
			targets:  []string{"note.md"},
			segments: 1,
		},
		{
			name:     "discarding output names no file to contain",
			line:     `make test 2>/dev/null`,
			segments: 1,
		},
		{
			name:     "moving a descriptor creates nothing",
			line:     `make test 2>&1`,
			segments: 1,
		},
		{
			name:     "a redirect inside quotes is text",
			line:     `echo "x > note.md"`,
			segments: 1,
		},
		{
			name:     "a reading redirect is not a write",
			line:     `cat < in.txt > out.txt`,
			targets:  []string{"out.txt"},
			segments: 1,
		},
	}

	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			segments, why := readSegments(tc.line, 0)
			if (why != "") != tc.open {
				t.Fatalf("read with the reason %q, want unreadable = %v", why, tc.open)
			}
			if tc.open {
				return
			}
			var targets []string
			for _, seg := range segments {
				targets = append(targets, seg.writeTargets()...)
			}
			if !sameStrings(targets, tc.targets) {
				t.Errorf("write targets = %q, want %q", targets, tc.targets)
			}
			if got, want := len(segments), tc.segments+len(tc.subs); got != want {
				t.Errorf("%d commands, want %d: %q", got, want, segmentTexts(tc.line))
			}
			for _, sub := range tc.subs {
				if !slices.Contains(segmentTexts(tc.line), sub) {
					t.Errorf("the substitution %q is not a command of its own: %q", sub, segmentTexts(tc.line))
				}
			}
		})
	}
}

// A wrapper's own options hide the command word, and what is behind it is still what runs.
// The branch that handled this returned early, so every structural question below it went
// unasked — which is a different failure from the pattern list missing a name. The second list
// is wrappers whose options CommandOf does not peel (a grammar it lacks, an option it does not
// know); one it does peel hands the command on as the command word (wrapperoperands_test.go).
func TestAWrapperDoesNotHideWhatItRuns(t *testing.T) {
	for _, line := range []string{
		`timeout 5 sh -c 'echo x > note.md'`,
		`nice -n 10 sh -c 'echo x > note.md'`,
		`env -u HOME sh -c 'echo x > note.md'`,
	} {
		name, args, _ := CommandOf(line)
		if inner, ok := nestedCommandLine(name, args, nil); !ok || inner != `echo x > note.md` {
			t.Errorf("%q: nested command line = %q, found = %v", line, inner, ok)
		}
	}

	for _, line := range []string{
		`xargs -n1 python3 -c "import os"`,
		`systemd-run --user find . -delete`,
		`env --made-up python3 -c "import os"`,
		// `sudo`'s OWN flags are peeled properly (see `peelSudo`), so `-u me` and `-p prompt` no longer
		// land here — an option neither list knows, `--made-up`, still does.
		`sudo --made-up sed -i s/a/b/ note.md`,
	} {
		_, args, _ := CommandOf(line)
		// No pattern list: every one of these is irreversible by SHAPE, which is the
		// question this function is for.
		if !hidesAnIrreversibleShape(args, bashPatterns{}, true) {
			t.Errorf("%q: the shape behind the wrapper was not seen", line)
		}
	}
}

func sameStrings(got, want []string) bool {
	if len(got) == 0 && len(want) == 0 {
		return true
	}
	return reflect.DeepEqual(got, want)
}
