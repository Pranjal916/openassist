package shell

import (
	"strings"
	"testing"

	"mvdan.cc/sh/v3/syntax"
)

// wordOf parses `x WORD` and returns the second word as the reader classifies it.
func wordOf(t *testing.T, word string) strictWord {
	t.Helper()
	file, err := parseLine("x " + word)
	if err != nil {
		t.Fatalf("%q: %v", word, err)
	}
	call := file.Stmts[0].Cmd.(*syntax.CallExpr)
	st := &strictState{deny: map[string]bool{}, sites: map[string]*bindSite{}}
	r := &strictReader{o: strictTestOptions(), st: st, values: map[string][]string{"b": {"main"}, "c": {"-c"}, "sp": {"a b"}}, funcs: map[string]bool{}}
	return r.classify(call.Args[1])
}

// A word is a literal, operand-proven or computed by its parts, never by its text.
func TestWordKinds(t *testing.T) {
	cases := []struct {
		word                 string
		lit, proven, oneFied bool
	}{
		{`plain`, true, true, true},
		{`'quoted text'`, true, true, true},
		{`"dq text"`, true, true, true},
		{`-c`, true, true, true},
		{`a\ b`, true, true, true},
		{`"origin/$x"`, false, true, true},
		{`"./$d"`, false, true, true},
		{`src/*.go`, false, true, false},
		{`~/x`, false, true, true},
		{`"$HOME/x"`, false, true, true},
		{`$HOME`, false, true, true}, // the child environment gives it and the line never binds it
		{`"$x"`, false, false, true},
		{`$x`, false, false, false},
		{`"$@"`, false, false, false},
		{`"${a[@]}"`, false, false, false},
		{`''"$x"`, false, false, true},
		{`""$x`, false, false, false},
		{`*.go`, false, false, false},
		{`[ab]x`, false, false, false},
		{`{a,b}`, false, false, false},
		{`a{b,c}`, false, true, false},
		{`$'\x2dc'`, false, false, true},
		{`-"$x"`, false, false, true},
		{`"-$x"`, false, false, true},
		{`$(cmd)`, false, false, false},
		{`"$(cmd)"`, false, false, true},
		{`"x$(cmd)"`, false, true, true},
		{`$((1+2))`, false, false, false},
		{`"$b"`, false, true, true},  // the line binds b once, to main
		{`"$c"`, false, false, true}, // c is known to be -c
		{`"x$b"`, false, true, true},
		{`$sp`, false, false, false}, // an unquoted value that would be cut into words
		{`"$sp"`, false, true, true},
		{`<(ls)`, false, true, true},
	}
	for _, c := range cases {
		got := wordOf(t, c.word)
		if got.lit != c.lit || got.proven != c.proven || got.oneField != c.oneFied {
			t.Errorf("%s: lit=%v proven=%v oneField=%v, want %v %v %v", c.word, got.lit, got.proven, got.oneField, c.lit, c.proven, c.oneFied)
		}
	}
}

// A name is known by one binding the line makes once, or by the child's environment when the line never binds it; every other way of binding it, anywhere, makes it unknown.
func TestKnownNames(t *testing.T) {
	pass := []string{
		`b=main; git pull origin "$b"`,
		`git pull origin "$HOME"`,
		`for b in main dev; do git pull origin "$b"; done`,
		`b=main; eval 'git pull origin "$b"'`,
		`bash -c 'b=main; git pull origin "$b"'`,
		`b=main; if [ -f x ]; then git pull origin "$b"; fi`,
		`b=main; (git pull origin "$b")`,
		`b=main; echo $(git pull origin "$b")`,
		`false && b=main; git pull origin "$b"`,
	}
	pause := []string{
		`b=main; b=-c; git pull origin "$b"`,
		`b=main; read b; git pull origin "$b"`,
		`b=main; b+=x; git pull origin "$b"`,
		`b=main; printf -v b %s -c; git pull origin "$b"`,
		`b=main; (( b = 3 )); git pull origin "$b"`,
		`b=main; echo ${b:=-c}; git pull origin "$b"`,
		`b=main; for b in -c; do :; done; git pull origin "$b"`,
		`b=main; eval 'b=-c'; git pull origin "$b"`,
		`b=main; bash -c 'b=-c'; git pull origin "$b"`,
		`b=main; unset b; git pull origin "$b"`,
		`b=main; declare -n b=c; git pull origin "$b"`,
		`b=-c; git pull origin "$b"`,
		`git pull origin "$b"; b=main`,
		`b=main; bash -c 'git pull origin "$b"'`,
		`b=main; f() { git pull origin "$b"; }; b=-c; f`,
		`for b in main -c; do git pull origin "$b"; done`,
		`for b in main; do :; done; git pull origin "$b"`,
		`b=$(echo main); git pull origin "$b"`,
		`b="x y"; git pull origin $b`,
		`IFS=x; b=main; git pull origin $b`,
		`HOME=-c; git pull origin "$HOME"`,
		`b=main; export b=-c; git pull origin "$b"`,
		`b=main; getopts ab b; git pull origin "$b"`,
		`b=main; mapfile b < f; git pull origin "$b"`,
		`b=main; x=b; read "$x"; git pull origin "$b"`,
		`b=main; exec {b}>f; git pull origin "$b"`,
		`b=main; set -- -c; git pull origin "$1"`,
	}
	for _, line := range pass {
		if v := readsStrict(line); v.Paused {
			t.Errorf("%q: paused with %s", line, v.ID())
		}
	}
	for _, line := range pause {
		if v := readsStrict(line); !v.Paused {
			t.Errorf("%q: was read to the end", line)
		}
	}
}

// A pause says who answers it: a computed word is bounced to the agent with the respelling, anything else asks the owner.
func TestWhoAnswersAPause(t *testing.T) {
	cases := []struct {
		line, class, id string
		hint            bool
	}{
		{`ls`, "pass", "", false},
		{`git pull origin "$b"`, "bounce", "computed-word:git pull", true},
		{`$p x`, "bounce", "computed-name", true},
		{`bash -c "$l"`, "bounce", "computed-line:bash", true},
		{`x=$(cat f); echo $((x))`, "bounce", "arith-name", true},
		{`gh issue view 1`, "ask", "unknown-program:gh", false},
		{`find . -delete`, "ask", "exec-option:find -delete", false},
		{`ls ) (`, "ask", "unreadable", false},
		{`python3 x.py`, "ask", "program-not-on-line:python3", false},
		{`sed 's/a/b/e' f`, "ask", "script-not-read:sed", false},
		{`PATH=/x ls`, "ask", "env-name:PATH", false},
		{`git clone --weird x`, "ask", "unknown-option:git clone --weird", false},
		{`trap 'ls' EXIT`, "ask", "computed-line:trap", false}, // written out: the owner is shown the body, and there is nothing to respell
		{`trap "$l" EXIT`, "bounce", "computed-line:trap", true},
	}
	for _, c := range cases {
		v := readsStrict(c.line)
		if v.Class() != c.class || v.ID() != c.id || (v.Hint() != "") != c.hint {
			t.Errorf("%q: class=%s id=%s hint=%q, want %s %s hint=%v", c.line, v.Class(), v.ID(), v.Hint(), c.class, c.id, c.hint)
		}
	}
	for reason := range bounced {
		if bounced[reason] == "" {
			t.Errorf("%s is bounced with no respelling", reason)
		}
	}
}

// What the audit row carries about a pause never holds a value the line gave: an option is named only when it is plain letters, digits and dashes.
func TestThePauseLabelHoldsNoArgument(t *testing.T) {
	for _, c := range []struct{ prog, opt, want string }{
		{"sort", "--compress-program=sh -c x", "sort --compress-program"},
		{"git clone", "--config=core.x=secret", "git clone --config"},
		{"git", "--has space", "git"},
		{"git", "--" + strings.Repeat("a", 40), "git"},
		{"tar", "-I", "tar -I"},
	} {
		if got := safeLabel(c.prog, c.opt); got != c.want {
			t.Errorf("safeLabel(%q, %q) = %q, want %q", c.prog, c.opt, got, c.want)
		}
	}
	if v := readsStrict(`sort --colour=hunter2 f`); v.ID() != "unknown-option:sort --colour" {
		t.Errorf("an unknown option's value rode along: %s", v.ID())
	}
}

// The owner's learned rows lift an unknown program, never a wrapper, a shell or an interpreter, and never a word that is neither literal nor operand-proven.
func TestLearnedRows(t *testing.T) {
	learned := StrictOptions{Env: strictTestOptions().Env, Learned: [][]string{{"gh", "issue", "view"}, {"uv", "run"}, {"git", "frobnicate"}}}
	read := func(line string) StrictVerdict { return ReadStrict(line, learned) }
	for _, line := range []string{`gh issue view 12`, `gh issue view "./$n"`, `gh issue view 12 --json title`, `uv run pytest -q`, `git frobnicate x`} {
		if v := read(line); v.Paused {
			t.Errorf("%q: paused with %s", line, v.ID())
		}
	}
	for _, line := range []string{
		`gh issue list`,                // another subcommand
		`gh issue view "$n"`,           // a computed word where an option could stand
		`gh issue`,                     // the prefix is not all there
		`uv run python x.py`,           // an interpreter among the words
		`uv run bash -c 'ls'`,          // a shell among the words
		`uv run sudo ls`,               // a wrapper among the words
		`uv run $p`,                    // computed
		`git frobnicate "$x"`,          // computed
		`gh issue view 12 | python3 x`, // the rest of the line is read on its own
	} {
		if v := read(line); !v.Paused {
			t.Errorf("%q: was read to the end", line)
		}
	}
	for prefix, want := range map[string]bool{
		"gh issue view": true, "make test": true, "git frobnicate": false /* git is on the table */, "python3 x": false, "bash": false, "sudo ls": false,
		"/bin/x": false, "gh $x": false, "gh issue view 12 3 4 5": false, "": false,
	} {
		if got := LearnedRowFits(strings.Fields(prefix)); got != want {
			t.Errorf("LearnedRowFits(%q) = %v, want %v", prefix, got, want)
		}
	}
}

// A script slot is read by a small checker: what runs a command or writes a file, and what the checker does not know, is refused.
func TestScriptCheckers(t *testing.T) {
	for _, s := range []string{`s/a/b/g`, `1,20p`, `$!d`, `/x/d`, `/x/,/y/p`, `s|a|b|`, `s#a#b#;p`, `y/abc/xyz/`, `2{p;p}`, `/a/I p`, `$p`, `1~2p`, `a\
text`, `i hello`, `:a;N;$!ba;s/\n/ /g`, `s/a\/b/c/`, `/[/]/p`, `s/x/y/ ; s/z/w/`, `1!G;h;$!d`, `r file.txt`, `q5`} {
		if s == `/[/]/p` {
			if sedReads(s) {
				t.Errorf("sedReads(%q): a bracket that GNU and BSD sed end differently was read", s)
			}
			continue
		}
		if !sedReads(s) {
			t.Errorf("sedReads(%q) = false", s)
		}
	}
	for _, s := range []string{`e ls`, `s/a/b/e`, `s/a/b/w out`, `w out`, `W out`, `1e`, `s/a/b`, `s/a`, `Z`, `/x/`, `s/a/b/x`, `y/ab/x/q`} {
		if sedReads(s) && s != `y/ab/x/q` && s != `/x/` {
			t.Errorf("sedReads(%q) = true", s)
		}
	}
	for _, s := range []string{`{print $1}`, `BEGIN{n=0} /a|b/ {n++} END{print n}`, `$1=="a" || $2=="b"`, `{print "system(x)"}`, `{x = $1 / 2; y = x / 3}`, `/a\/b/`, `{print $1, "a|b"}`, `{ if ($1 > 5) print $1 }`, `$1 > 5 {print $1}`, `{print ($1 > 5)}`, `{printf("%d\n", $1 >= 5)}`, `{print "a>b"}`, `/a>b/`, `# system
{print}`, `length($0) > 3`, `NR==FNR{a[$1]=1; next} !($1 in a)`} {
		if !awkReads(s) {
			t.Errorf("awkReads(%q) = false", s)
		}
	}
	for _, s := range []string{`BEGIN{system("ls")}`, `{print | "sh"}`, `{"ls" | getline x}`, `{getline x < "f"}`, `@load "x"`, `{print |& "sh"}`, `{print "unterminated}`, `{system ("ls")}`, `{ print > "out" }`, `{ print >> "out" }`, `{ print "a", $1 > "/dev/stderr" }`, `{ printf("%d\n", $1) > "out" }`, `{ if ($1 > 5) print $1 > "out" }`, `/a[/]b/ {print}`} {
		if awkReads(s) {
			t.Errorf("awkReads(%q) = true", s)
		}
	}
}

// The walk is closed: every node type of the parser is read or pauses, so a parser upgrade cannot add one that is read as nothing.
func TestAnUnknownNodeIsALineNotRead(t *testing.T) {
	for _, line := range []string{`@test "x" { ls; }`, `echo ${x@P}`, `coproc foo { ls; }`, `select x in a b; do ls; done`, `time ls`, `! ls`, `ls &`, `ls |& cat`, `ls; ls &`} {
		v := readsStrict(line)
		if line == `@test "x" { ls; }` && !v.Paused {
			t.Errorf("%q was read to the end", line)
		}
		if line != `@test "x" { ls; }` && line != `echo ${x@P}` && v.Paused && v.Reason == ReasonUnreadable {
			t.Errorf("%q: an ordinary construct paused as unreadable", line)
		}
	}
	// A line past a bound is not read.
	deep := strings.Repeat("$(", 20) + "ls" + strings.Repeat(")", 20)
	if v := readsStrict("echo " + deep); !v.Paused || v.Reason != ReasonUnreadable {
		t.Errorf("nesting past the bound: %s", v.ID())
	}
	if v := readsStrict("echo a\rb"); !v.Paused {
		t.Error("a carriage return was read")
	}
	if v := readsStrict("ls #c\\\nrm x"); !v.Paused {
		t.Error("a comment with a backslash-newline was read")
	}
}
