package shell

import (
	"fmt"
	"strings"
	"testing"
	"time"
)

// The label on the audit row is a name and never a word that could be a secret. The program, subcommand and option words of a pause are the line's own (an agent chose them), so a
// token in the program slot (`AKIA… x`) or an option slot (`--ghp_…`) must not reach the row, and neither must anything that merely sits long in one.
func TestTheAuditLabelNeverHoldsATokenShapedWord(t *testing.T) {
	tokens := []string{
		"AKIAIOSFODNN7EXAMPLE",                     // an AWS key id
		"ghp_" + strings.Repeat("a1B2", 9),         // a GitHub token
		"sk-ant-api03-" + strings.Repeat("x9", 20), // a provider key
		"k3j9x2m8q1w7z5v4b6n0",                     // random lower case and digits
		"0123456789abcdef0123",                     // a hash prefix
		"eyJhbGciOiJIUzI1NiJ9",                     // the head of a JWT
		strings.Repeat("a", maxLabel+1),            // a plain word that is just too long
		"p4ssw0rdHunter2",                          // a password with every kind of character
	}
	for _, tok := range tokens {
		if isName("GIT_CONFIG_" + tok) { // the family named by a prefix: what follows is the line's own
			if got := readsStrict("GIT_CONFIG_" + tok + "=1 ls").ID(); got != "env-name:GIT_CONFIG_" {
				t.Errorf("GIT_CONFIG_%s: %s", tok, got)
			}
		}
		for _, c := range []struct{ line, id string }{
			{tok + " x", "unknown-program:other"},
			{"git " + tok + " x", "unknown-program:git"},
			{"sort --" + tok + " f", "unknown-option:sort"},
			{"find . -" + tok, "unknown-option:find"},
			{"git clone --" + tok + " a b", "unknown-option:git clone"},
			{"/usr/local/bin/" + tok + " x", "unknown-program:other"},
		} {
			v := readsStrict(c.line)
			if v.ID() != c.id {
				t.Errorf("%q: id %q, want %q", c.line, v.ID(), c.id)
			}
			if strings.Contains(v.ID(), tok) {
				t.Errorf("%q: the label carries the word: %s", c.line, v.ID())
			}
		}
	}
}

// The names the shadow week exists to count keep their labels: a program name is plain words, digits and `-_.+`, and the cap leaves room for the long ones.
func TestARealProgramNameKeepsItsLabel(t *testing.T) {
	for _, name := range []string{"gh", "uv", "npx", "docker", "make", "go", "npm", "gofmt", "x86_64-linux-gnu-gcc-12", "python3.12.1", "pdftotext", "7z", "mkfs.ext4",
		"update-alternatives", "docker-credential-pass", "PlistBuddy", "cargo-llvm-cov", "aarch64-linux-gnu-gcc", "clang++-17", "g++", "limactl", "sips", "openssl"} {
		if name == "python3.12.1" && strictTable[name] != nil {
			continue
		}
		if got := readsStrict(name + " x").ID(); got != "unknown-program:"+name {
			t.Errorf("%s: %s", name, got)
		}
	}
}

// Whatever a caller hands the reader's pause, the verdict keeps only words that fit: the check is at the one place a verdict is made, so a new caller cannot forget it.
func TestAVerdictNeverCarriesAWordThatDoesNotFit(t *testing.T) {
	for _, program := range []string{"AKIAIOSFODNN7EXAMPLE", "git ghp_" + strings.Repeat("a1B2", 9), "git clone --" + strings.Repeat("z", 40), "has space\tand tab", "uniçode", "a=b", "x;y"} {
		r := &strictReader{st: &strictState{}}
		r.ask(ReasonUnknownOption, program)
		if got := r.st.verdict.Program; got != "other" {
			t.Errorf("%q kept as %q", program, got)
		}
	}
	r := &strictReader{st: &strictState{}}
	r.ask(ReasonUnknownOption, "git clone --depth")
	if got := r.st.verdict.Program; got != "git clone --depth" {
		t.Errorf("a plain label was changed to %q", got)
	}
}

// The parser recurses on a block, a compound command, a parameter expansion and an operator before an operand, so its stack grows with their nesting, and a stack overflow is not
// recoverable. The size bound alone allows about 30,000 levels; the count of each opener is capped before the parser sees the line, as the parentheses are.
func TestNestingPastTheCapIsRefusedBeforeTheParser(t *testing.T) {
	n := maxNestOpeners + 1
	deep := map[string]string{
		"blocks":           strings.Repeat("{ ", n) + "ls" + strings.Repeat("; }", n),
		"blocks, unclosed": strings.Repeat("{ ", 30000) + "ls",
		"ifs":              strings.Repeat("if a; then ", n) + "ls" + strings.Repeat("; fi", n),
		"whiles":           strings.Repeat("while a; do ", n) + "ls" + strings.Repeat("; done", n),
		"fors":             strings.Repeat("for i in a; do ", n) + "ls" + strings.Repeat("; done", n),
		"cases":            strings.Repeat("case a in a) ", n) + "ls" + strings.Repeat(";; esac", n),
		"negated blocks":   strings.Repeat("! { ", n) + "ls" + strings.Repeat("; }", n),
		"negations in [[":  "[[ " + strings.Repeat("! ", n) + "-n x ]]",
		"negations in $((": "echo $((" + strings.Repeat("!", 30000) + "1))",
		"parameters":       "echo " + strings.Repeat("${a:-", n) + "x" + strings.Repeat("}", n),
	}
	for name, line := range deep {
		start := time.Now()
		v := readsStrict(line)
		if !v.Paused || v.Reason != ReasonUnreadable {
			t.Errorf("%s (%d bytes): %s", name, len(line), v.ID())
		}
		if took := time.Since(start); took > wall(200*time.Millisecond) {
			t.Errorf("%s: refused after %v, so the parser ran", name, took)
		}
	}
	// What the cap leaves alone: a line with many ordinary uses of the same characters is read.
	for name, line := range map[string]string{
		"a thousand parameters":   strings.Repeat("echo ${a} ", 1000),
		"a thousand blocks":       strings.Repeat("{ ls; }; ", 1000),
		"a thousand negations":    strings.Repeat("! test -f x; ", 1000),
		"a thousand ifs":          strings.Repeat("if [ -f x ]; then ls; fi; ", 1000),
		"nesting a person writes": "for i in a b; do if [ -f x ]; then { ls; ! test -f y; }; fi; done",
	} {
		if v := readsStrict(line); v.Paused {
			t.Errorf("%s paused with %s", name, v.ID())
		}
	}
	// A keyword inside a longer word is not an opener.
	if nestsTooDeep(strings.Repeat("diff verify gift ", 10000)) {
		t.Error("`if` inside a word was counted")
	}
}

// THE TIME CEILING. The walk is linear in the line: each shape below is as long as the size bound allows and reads in a few milliseconds, so a ceiling a hundred times that fails only
// for an edit that makes some shape quadratic (a word re-read for every word, a pass that rescans the line). The shapes are the ones with a walk of their own: a long list, a long
// pipeline, many bindings and uses of one name, many words in one command, deep nesting that is under the cap, and the readers of scripts, arithmetic and git.
func TestAShapeAtTheSizeBoundReadsWithinTheCeiling(t *testing.T) {
	const ceiling = 2 * time.Second
	for name, line := range worstShapes() {
		if len(line) > maxLineBytes {
			t.Fatalf("%s is %d bytes, past the size bound the test is about", name, len(line))
		}
		start := time.Now()
		v := readsStrict(line)
		if took := time.Since(start); took > wall(ceiling) {
			t.Errorf("%s: %d bytes took %v (verdict %s)", name, len(line), took, v.ID())
		}
		if v.Reason == ReasonUnreadable {
			t.Errorf("%s was refused before it was read, so its time proves nothing", name)
		}
	}
}

// BenchmarkStrictWorstShapes prints the cost of each shape (`go test -bench StrictWorst ./internal/shell`), so a slowdown is seen as a number before it is a ceiling.
func BenchmarkStrictWorstShapes(b *testing.B) {
	for name, line := range worstShapes() {
		b.Run(name, func(b *testing.B) {
			b.SetBytes(int64(len(line)))
			for b.Loop() {
				readsStrict(line)
			}
		})
	}
}

func worstShapes() map[string]string {
	var uses, binds, declares strings.Builder
	for i := 0; i < 2000; i++ {
		fmt.Fprintf(&binds, "v%d=%d; ", i, i)
		fmt.Fprintf(&uses, "echo \"$v%d\"; ", i)
	}
	for i := 0; i < 2500; i++ {
		fmt.Fprintf(&declares, "declare v%d=1; ", i)
	}
	return map[string]string{
		"bindings then uses":   binds.String() + uses.String(),
		"declarations":         declares.String(),
		"one name, many uses":  "b=main; " + strings.Repeat("git pull origin \"$b\"; ", 2500),
		"a list":               strings.Repeat("ls && ", 10000) + "ls",
		"a pipeline":           strings.Repeat("ls | ", 12000) + "ls",
		"words of one command": "ls " + strings.Repeat("a ", 30000),
		"words of one git":     "git log " + strings.Repeat("a ", 30000),
		"wrappers":             strings.Repeat("nice ", 12000) + "ls",
		"env wrappers":         strings.Repeat("env A=b ", 7000) + "ls",
		"find -exec":           "find . " + strings.Repeat("-exec ls ", 7000),
		"xargs options":        "xargs " + strings.Repeat("-n1 ", 15000) + "ls",
		"substitutions":        "echo " + strings.Repeat("$(ls) ", 700),
		"parameters":           "echo " + strings.Repeat("${a:-b} ", 500),
		"arithmetic":           "echo " + strings.Repeat("$((1+2)) ", 2000),
		"reads":                strings.Repeat("read x; ", 7000),
		"functions":            strings.Repeat("f() { ls; }; ", 4000) + "f",
		"redirections":         "ls " + strings.Repeat("2>&1 ", 12000),
		"a long word":          "echo " + strings.Repeat("a", 60000),
		"quoted parts":         "echo \"" + strings.Repeat("$a", 20000) + "\"",
		"an array":             "a=(" + strings.Repeat("x ", 30000) + ")",
		"a test":               "[[ " + strings.Repeat("a == b && ", 5000) + "a == b ]]",
		"a sed script":         "sed '" + strings.Repeat("s/a/b/;", 9000) + "' f",
		"an awk script":        "awk '{" + strings.Repeat("x=1;", 15000) + "}' f",
		"blocks at the cap":    strings.Repeat("{ ", maxNestOpeners) + "ls" + strings.Repeat("; }", maxNestOpeners),
		"ifs at the cap":       strings.Repeat("if a; then ", maxNestOpeners) + "ls" + strings.Repeat("; fi", maxNestOpeners),
		"subshells at the cap": strings.Repeat("(", maxParens) + "ls" + strings.Repeat(")", maxParens),
		"substitution nesting": strings.Repeat("echo $(", maxNestDepth) + "ls" + strings.Repeat(")", maxNestDepth),
		"a line of one letter": strings.Repeat("a", maxLineBytes),
	}
}

// A learned row is matched against every word of the line, so a row list and a long line together are the product of the two. The owner teaches a few rows; this holds the cost at
// the most a person could.
func TestLearnedRowsReadWithinTheCeiling(t *testing.T) {
	var learned [][]string
	for i := 0; i < 200; i++ {
		learned = append(learned, []string{"tool" + fmt.Sprint(i), "sub", "run"})
	}
	o := StrictOptions{Env: strictTestOptions().Env, Learned: learned}
	line := "tool199 sub run " + strings.Repeat("a ", 30000)
	start := time.Now()
	if v := ReadStrict(line, o); v.Paused {
		t.Errorf("paused with %s", v.ID())
	}
	if took := time.Since(start); took > wall(2*time.Second) {
		t.Errorf("200 learned rows over %d bytes took %v", len(line), took)
	}
}

// THE OPEN BYPASSES OF THE SPELLING READER. There are lines the reader in shell.go passes while a real shell runs the bare line; the strict reader names every program and option of
// a line or pauses, so each of them pauses here, and they stop reaching a shell when the strict reader decides (docs/specs/shell-allowlist.md, "What ships today: shadow"). Each is also in the fixtures.
func TestTheLinesOfIssues2915And2926Pause(t *testing.T) {
	lines := []string{
		`c=-c; git clone "$c"'' core.hooksPath=./h src d`,
		`a=(-c core.hooksPath=./h); git clone "${a[@]}" src d`,
		`for c in -c; do git clone "$c" core.hooksPath=./h src d; done`,
		`set -- -c core.hooksPath=./h; git clone "$@" src d`,
		`bash -c 'c=-c; git clone "$c" core.hooksPath=./h src d'`,
		`chroot / $SHELL -l -c reboot`,
		`chroot / $SHELL -x -c reboot`,
		`chroot / $SHELL -o pipefail -c reboot`,
		`chroot / $SHELL --login -c reboot`,
		`chroot / $SHELL -c[o] pipefail 'rm -rf x'`,
		`chroot / $SHELL -[c][o] pipefail 'rm -rf x'`,
		`chroot / $SHELL -[o]c pipefail 'rm -rf x'`,
		`c=-c; git clone "$c$d" core.hooksPath=./h src d`,
		`c=-; git clone "${c}c" core.hooksPath=./h src d`,
		`o=(--upload-pack); git fetch "$o" x`,
		`chroot / $SHELL -c[o] pipefail 'rm -rf x'`,
		`c=-c; git clone "$c$d" core.hooksPath=./h src d`,
		`c=-; git clone "${c}c" core.hooksPath=./h src d`,
	}
	for _, line := range lines {
		if v := readsStrict(line); !v.Paused {
			t.Errorf("%q was read to the end", line)
		}
		found := false
		for _, file := range []string{"pause.txt", "pause_legacy.txt"} {
			for _, entry := range fixtureLines(t, file) {
				if _, l, _ := strings.Cut(entry, "\t"); l == line {
					found = true
				}
			}
		}
		if !found {
			t.Errorf("%q is in neither pause fixture", line)
		}
	}
}

// `git difftool` starts a program by design: the design lists it as a git row with its own options, the table does not, and it pauses as a program the owner is asked about.
func TestGitDifftoolPauses(t *testing.T) {
	for _, line := range []string{`git difftool HEAD~1`, `git difftool -x ./x a b`, `git difftool --tool=vimdiff`} {
		if v := readsStrict(line); v.ID() != "unknown-program:git difftool" || v.Class() != "ask" {
			t.Errorf("%q: %s %s", line, v.Class(), v.ID())
		}
	}
}
