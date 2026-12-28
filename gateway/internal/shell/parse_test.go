package shell

import (
	"slices"
	"strings"
	"testing"
)

// Lines the hand reader read differently from bash and the parser reads as bash does. Each was a command the line ran that no rail saw.
func TestTheParserReadsWhatTheHandReaderMisread(t *testing.T) {
	patterns := []string{"rm", "curl", "git push", "git reset --hard", "npm publish"}
	nl := "\\\n"
	for _, line := range []string{
		// A continuation, then a comment, then a command on its own line.
		"echo a;" + nl + "#x" + nl + "rm -rf x", "echo a;" + nl + "#x" + nl + "git push origin main",
		// A subcommand in quotes is the subcommand.
		"git 'push' origin main", `git "push" origin main`, "git p'ush' origin main", `git "reset" --hard`, "npm 'publish'", `git 'reset' '--hard'`,
		// A word that holds braces is one word, not cut at them.
		`env -u {fd}\>o rm -rf x`, `env -u {x}y rm -rf x`, "env -u {" + strings.Repeat("a", 3000) + "}>o X rm -rf x",
		// A here-document fed to a shell is a program, and the body of an unquoted one runs its substitutions.
		"bash <<'EOF'\nrm -rf x\nEOF", "cat <<EOF\n$(rm -rf x)\nEOF", "cat <<EOF | sh\nls\nEOF",
		// A redirection stands anywhere in a command, in front of the command word and among a wrapper's options.
		"> out git push origin main", "nice -n > out 5 rm -rf x", "2>/dev/null LD_PRELOAD=./x.so ls", "{fd}>out rm -rf x",
	} {
		if !IsIrreversible(line, patterns) {
			t.Errorf("did not pause for approval: %q", line)
		}
	}
	// What the parser reads as data stays data: a quoted here-document's body, a comment, a quoted operator.
	for _, line := range []string{"cat <<'EOF'\nrm -rf x\nEOF", "cat <<EOF\nrm -rf x\nEOF", "echo a # rm -rf x", "echo 'a; rm -rf x'", `echo "a && rm -rf x"`, `echo a\;rm`} {
		if IsIrreversible(line, patterns) {
			t.Errorf("paused on text that runs nothing: %q", line)
		}
	}
}

// A line the parser cannot read, or reads differently from a shell where a comment is concerned, or past a bound, is a line nothing here can say anything of: it pauses, and the write arm says
// it cannot tell, whatever the line spells.
func TestALineTheParserCannotReadPauses(t *testing.T) {
	patterns := []string{"rm"}
	for name, line := range map[string]string{
		"an unterminated quote":                  "echo 'never closed",
		"an unterminated substitution":           "echo $(ls",
		"a keyword with nothing to close":        "done",
		"an arithmetic body that never closes":   "(( unfinished",
		"an array subscript before a command":    "a[1]=x ls",
		"a carriage return":                      "echo a\\\r\nrm -rf x",
		"a NUL":                                  "echo a\x00b",
		"a comment that touches a word":          "arr=(a)#x; ls",
		"a comment that touches an operator":     "true;#x",
		"a comment that holds a continuation":    "echo a # c \\\nls",
		"a line past the size bound":             "echo " + strings.Repeat("a", maxLineBytes),
		"more parentheses than the parser reads": strings.Repeat("(", maxParens+1) + "ls" + strings.Repeat(")", maxParens+1),
		"a megabyte of opening parentheses":      strings.Repeat("(", 1<<20),
		"nesting past the bound":                 strings.Repeat("echo $(", maxNestDepth+2) + "ls" + strings.Repeat(")", maxNestDepth+2),
	} {
		if !IsIrreversible(line, patterns) {
			t.Errorf("%s: did not pause", name)
		}
		if got := Classify(line, "/work"); !got.Uncertain || got.Why == "" {
			t.Errorf("%s: the write arm did not say it cannot tell (%+v)", name, got)
		}
		if _, ok := Commands(line); ok {
			t.Errorf("%s: a ceiling admitted a line that was not read", name)
		}
		// A line that was not read is read as written: any word of it that names a pattern names it (see TestAnUnreadableLineNamingAGuardedFileOrToolIsHeldByTheDenyRails).
		if got, want := NamedBy(line, []string{"rm"}), slices.Contains(strings.Fields(line), "rm"); got != want {
			t.Errorf("%s: NamedBy = %v for a line that was not read, want %v", name, got, want)
		}
	}
	// A line near the bound is read, not refused.
	if _, why := readSegments("echo "+strings.Repeat("a", maxLineBytes/2), 0); why != "" {
		t.Errorf("half the size bound was refused: %s", why)
	}
	if _, why := readSegments(strings.Repeat("(", maxParens/2)+"ls"+strings.Repeat(")", maxParens/2), 0); why != "" {
		t.Errorf("half the parenthesis bound was refused: %s", why)
	}
}

// What the walk yields: the commands a line runs, wherever they stand, as words with their quoting resolved by the parser and redirections kept apart.
func TestTheWalkYieldsEachSimpleCommandWithItsRedirections(t *testing.T) {
	for line, want := range map[string][]string{
		"ls -l | wc":                        {"ls -l", "wc"},
		"a && b || c; d &":                  {"a", "b", "c", "d"},
		"echo $(ls) `id`":                   {"echo $(ls) $(id)", "ls", "id"},
		"for f in a b; do rm $f; done":      {"for f in a b", "rm $f"},
		"if a; then b; else c; fi":          {"a", "b", "c"},
		"{ a; b; } > out":                   {"a", "b", "> out"},
		"(cd /; ls)":                        {"cd /", "ls"},
		"f() { rm x; }; f":                  {"rm x", "f"},
		"cat <<EOF\nbody $(id)\nEOF":        {"cat << EOF", "id"},
		"echo a > o 2>&1":                   {"echo a > o 2>&1"},
		"FOO='a b' bar baz":                 {"FOO='a b' bar baz"},
		"export A=1 B=$(c)":                 {"export A=1 B=$(c)", "c"},
		"x=$((1+2))":                        {"x=$((1+2))", "let 1+2"},
		"echo r\\\nm":                       {"echo rm"},
		"time ls":                           {"ls"},
		"case $x in a) b;; *) c;; esac":     {"b", "c"},
		"coproc NAME { ls; }":               {"coproc NAME", "ls"},
		"select s in a b; do echo $s; done": {"select s in a b", "echo $s"},
		"bash -c 'a; b'":                    {"bash -c 'a; b'", "a", "b"},
		"eval \"rm -rf x\"":                 {"eval \"rm -rf x\"", "rm -rf x"},
		"[[ a -eq PATH=0 ]] && ls":          {"[[ a -eq PATH=0 ]]", "ls"},
		"echo {a,b}":                        {"echo {a,b}", "echo a b"},
	} {
		got := segmentTexts(line)
		slices.Sort(got)
		w := slices.Clone(want)
		slices.Sort(w)
		if !slices.Equal(got, w) {
			t.Errorf("%q was cut into %q, want %q", line, got, want)
		}
	}
	segments, _ := readSegments("a >o 2>&1 {fd}<in b", 0)
	if len(segments) != 1 || !slices.Equal(segments[0].words, []string{"a", "b"}) {
		t.Fatalf("the words of a command with redirections: %+v", segments)
	}
	var redirs []string
	for _, r := range segments[0].redirs {
		redirs = append(redirs, r.fd+"|"+r.op+"|"+r.target)
	}
	if !slices.Equal(redirs, []string{"|>|o", "2|>&|1", "{fd}|<|in"}) {
		t.Errorf("redirections: %q", redirs)
	}
}

// A redirection writes a file whether or not a command stands before it: `> out` truncates one, and the bare `>` entry of the policy list stops for that.
func TestARedirectionWithNoCommandStillWrites(t *testing.T) {
	for _, line := range []string{"> out", ">> out", "2> err", "{ ls; } > out", "(ls) > out", "for f in a; do ls; done > out", "if a; then b; fi > out", "2>/dev/null > out", "> out; ls", "&> out", "{fd}> out"} {
		if !IsIrreversible(line, []string{">"}) {
			t.Errorf("did not pause for the `>` entry: %q", line)
		}
		if !NamedBy(line, []string{">"}) {
			t.Errorf("a pattern list with `>` did not name: %q", line)
		}
		if IsIrreversible(line, []string{"rm"}) {
			t.Errorf("paused without the `>` entry: %q", line)
		}
	}
	for _, line := range []string{"< in", "ls 2>&1", ">&2", "2>/dev/null", "> /dev/null", "ls > /dev/null", "<<< x", "{ ls; } 2>&1"} {
		if IsIrreversible(line, []string{">"}) {
			t.Errorf("paused though nothing is written: %q", line)
		}
	}
	// A destination nobody can name stops with no `>` entry, command or not.
	for _, line := range []string{"> $UNSET_X/note.md", "{ ls; } > $(getpath)/note.md", "> ~otheruser/x"} {
		if !IsIrreversible(line, nil) || !Classify(line, "/work").Uncertain {
			t.Errorf("a computed destination did not stop: %q", line)
		}
	}
}
