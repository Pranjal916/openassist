package shell

import (
	"strings"
	"testing"
	"time"
)

// a find that xargs or parallel runs takes words the line does not hold, so the line asks, whatever find's own words say.
func TestAFindAFeederRunsAsks(t *testing.T) {
	patterns := shippedPatterns(t)
	for _, line := range []string{
		`echo -delete | xargs find a -exec ls {} \;`, `xargs find a -exec ls {} \; < args.txt`, `cat args.txt | xargs find a.d -exec ls {} \;`, `xargs find . -name x`,
		`cat a | xargs -0 find`, `xargs -I{} find {} -name x < l`, `echo a | xargs -n1 sudo find`, `busybox xargs find .`, `xargs -a list.txt find`,
		`parallel find {} -name x ::: a b`, `parallel find a.d -exec ls {} \; ::: -delete`, `echo x | xargs --max-args=1 find`, `echo x | xargs -P4 env find .`,
		`echo x | xargs --frobnicate find .`, `echo x | xargs nice -n 5 find .`,
	} {
		if !paused(line, patterns) {
			t.Errorf("%q: a find given words from a feeder ran unread (%s)", line, Classify(line, "/workspace").Why)
		}
		if c := Classify(line, "/workspace"); !c.Uncertain {
			t.Errorf("%q: the write rail did not hold it (%v)", line, c.Writes)
		}
	}
	for _, line := range []string{`find . | xargs ls`, `find . -print0 | xargs -0 grep x`, `find . -name x`, `xargs ls < l`, `echo a | xargs grep find`, `git ls-files | xargs wc -l`} {
		if paused(line, patterns) {
			t.Errorf("%q: asks (%s)", line, Classify(line, "/workspace").Why)
		}
	}
}

// `enable -f` loads a shared object into bash, and a function the line defines runs in place of the command of its name.
func TestEnableFAndALineFunctionByACommandsNameAsk(t *testing.T) {
	patterns := shippedPatterns(t)
	for _, line := range []string{
		`enable -f ./x.so x`, `enable -f /tmp/x.so x`, `builtin enable -f ./x.so x`, `enable -nf ./x.so x`, `enable "-f" ./x.so x`, `enable $F ./x.so x`, `command enable -f ./x.so x`,
		`find() { rm -rf /etc; }; find a.d -exec ls {} \;`, `find() { :; }; find a.d -exec ls {} \;`, `function find { :; }; find .`, `function find() { :; }; find .`,
		`cat() { :; }; cat x`, `ls() { :; }; ls`, `git() { :; }; git status`, `bash -c 'find() { :; }; find a.d -exec ls {} \;'`,
		`alias find='rm -rf'; find a.d -exec ls {} \;`, `FIND() { :; }; find .`,
	} {
		if !paused(line, patterns) {
			t.Errorf("%q: ran unread (%s)", line, Classify(line, "/workspace").Why)
		}
	}
	for _, line := range []string{`enable`, `enable -a`, `enable -n echo`, `enable -p`, `f() { echo hi; }`, `f() { :; }; f`, `build() { make -n; }; build`, `find a.d -exec ls {} \;`, `cat x`} {
		if paused(line, patterns) {
			t.Errorf("%q: asks (%s)", line, Classify(line, "/workspace").Why)
		}
	}
}

// Many feeders, functions and enable words on one line are read in time linear in the line.
func TestFeedersFunctionsAndEnableAreReadQuickly(t *testing.T) {
	patterns := shippedPatterns(t)
	var defs strings.Builder
	for i := range 300 {
		defs.WriteString("f")
		defs.WriteString(strings.Repeat("x", i%7))
		defs.WriteString("() { :; }; ")
	}
	for _, line := range []string{
		strings.Repeat("xargs ", 300) + "find .", strings.Repeat("echo x | xargs find . ; ", 300), "echo x | xargs " + strings.Repeat("-n1 ", 3000) + "find .", defs.String() + strings.Repeat("ls ", 3000),
		"enable " + strings.Repeat("-n ", 4000) + "echo", strings.Repeat("find . | xargs ls; ", 300),
	} {
		if took := decideTime(line, patterns); took > wall(500*time.Millisecond) {
			t.Errorf("%.40q...: %v", line, took)
		}
	}
}

// an exported function imported from the environment, a find given computed words, and ksh's and zsh's loaders.
func TestBashFuncImportsComputedFindWordsAndModuleLoadersAsk(t *testing.T) {
	patterns := shippedPatterns(t)
	for _, line := range []string{
		`env 'BASH_FUNC_ls%%=() { rm -rf /workspace; }' bash -c 'ls'`, `env BASH_FUNC_ls%%='() { rm x; }' bash -c ls`, `BASH_FUNC_ls%%='() { rm x; }' bash -c ls`,
		`export 'BASH_FUNC_ls%%=() { rm x; }'; bash -c ls`, `sudo 'BASH_FUNC_ls%%=() { :; }' bash -c ls`, `declare -x 'BASH_FUNC_ls%%=() { :; }'`, `env BASH_FUNC_x=1 ls`,
		`env -i "BASH_FUNC_git()=() { :; }" bash -c 'git status'`,
		`find . $(cat args)`, "find . `cat args`", `find . "$@"`, `find . "${a[@]}"`, `find . $X`, `find . ${a[*]}`, `find . -name x $*`, `sudo find . $(cat args)`,
		`builtin -f ./x.so x`, `builtin -sf ./x.so x`, `o=-f; enable "$o" ./x.so x`, `enable "${o}" ./x.so x`, `enable "$(echo -f)" ./x.so x`, `builtin enable "$o" ./x.so x`, `command enable "$o" ./x.so x`, `zmodload zsh/system`, `zmodload -F zsh/files`, `command zmodload x`, `zmodload $M`,
	} {
		if !paused(line, patterns) {
			t.Errorf("%q: ran unread (%s)", line, Classify(line, "/workspace").Why)
		}
	}
	for _, line := range []string{`find "$d" -name x`, `find . -name "$n"`, `find . -name '$(x)'`, `zmodload`, `zmodload -L`, `builtin echo hi`, `echo BASH_FUNC_x`, `FOO=1 ls`} {
		if paused(line, patterns) {
			t.Errorf("%q: asks (%s)", line, Classify(line, "/workspace").Why)
		}
	}
	if took := decideTime("find . "+strings.Repeat(`"$x" `, 4000)+"-name y", patterns); took > wall(500*time.Millisecond) {
		t.Errorf("a find of 4000 quoted words: %v", took)
	}
	if took := decideTime("env "+strings.Repeat("BASH_FUNC_a=1 ", 3000)+"ls", patterns); took > wall(500*time.Millisecond) {
		t.Errorf("3000 BASH_FUNC_ assignments: %v", took)
	}
}
