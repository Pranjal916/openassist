package shell

import (
	"strings"
	"testing"
)

// A glob in the command word is replaced by the file it matches, so it is as computed as a quote: `/bin/r[m] -rf y` ran /bin/rm in real bash (the file was gone afterwards), and every
// line below did, on both rails, unpaused. The lone `[` and `[[` are the test builtin, `*` and `[…]` in an argument are the command's own, and a pattern the policy names pauses by name.
func TestAGlobInTheCommandWordIsComputed(t *testing.T) {
	patterns := []string{"rm", "git push"}
	for _, line := range []string{
		`/bin/r[m] -rf y`, `/bin/r? -rf y`, `/bin/[r]m -rf y`, `/bin/r[a-m] -rf y`, `/bin/[!a-q]m -rf y`, `r[m] -rf y`, `* -rf y`, `/bin/* y`, `/bin/r* y`, `g?t push origin main`, `/usr/bin/g[i]t push origin main`,
		`nice /bin/r[m] -rf y`, `env /bin/r[m] -rf y`, `time /bin/r[m] -rf y`, `command /bin/r[m] -rf y`, `exec /bin/r[m] -rf y`, `FOO=1 /bin/r[m] y`, `sudo /bin/r[m] y`, `timeout 5 /bin/r[m] y`,
		`echo y | xargs /bin/r[m]`, `find . -name y -exec /bin/r[m] {} \;`, `find . -exec env /bin/r[m] {} \;`, `ls; /bin/r[m] y`, `echo $(/bin/r[m] y)`, `( /bin/r[m] y )`, `{ /bin/r[m] y; }`,
		`bash -c '/bin/r[m] y'`, `sudo -u me /bin/r[m] y`,
		// An extended glob, which `shopt -s extglob` (a line of the same input) turns on: any `(` in a command name.
		"shopt -s extglob\n/bin/@(rm) -rf y", "shopt -s extglob\n/bin/r@(m) -rf y", "shopt -s extglob\n/bin/+(r)m -rf y", "shopt -s extglob\n/bin/?(r)m -rf y", "shopt -s extglob\n/bin/!(x*|a*)m -rf y",
		"shopt -s extglob\n/bin/*(r)m -rf y", "shopt -s extglob\nnice /bin/@(rm) -rf y", "shopt -s extglob\nenv /bin/@(rm) -rf y", `/bin/@(rm) -rf y`, `@(rm) y`, `g@(it) push origin main`,
	} {
		if !IsIrreversible(line, patterns) {
			t.Errorf("a glob command word was not stopped on the attention rail: %s", line)
		}
		if strings.Contains(line, "find") {
			continue // what a find runs is read by the attention rail only
		}
		if !Classify(line, "/work").Uncertain {
			t.Errorf("a glob command word was not held on the write arm: %s", line)
		}
	}
	for _, line := range []string{
		`[ -f x ]`, `[ -f x ] && echo ok`, `[[ -f x ]]`, `[[ a == b* ]]`, `test -f x`, `[ a = b ]`, `[ ! -d x ]`, `[ "$a" = "[b]" ]`, `ls *.go`, `ls -d [a-z]*`, `echo [abc]`, `echo *`, `cat x?`, `/bin/ls y`,
		`git log -- '*.go'`, `grep '[x]' f`, `grep -r "r?m" .`, `printf '%s\n' *`, `for f in *; do echo "$f"; done`, `case x in [a-z]*) echo ok;; esac`,
		`echo '(x)'`, `echo "@(x)"`, `arr=(a b); echo ${arr[0]}`, `(cd /; ls)`, `ls <(true)`, `f() { :; }; f`, `diff <(ls a) <(ls b)`, `echo @(x)`,
	} {
		if IsIrreversible(line, patterns) {
			t.Errorf("paused a line whose command word holds no glob: %s", line)
		}
		if Classify(line, "/work").Uncertain {
			t.Errorf("held a line whose command word holds no glob: %s", line)
		}
	}
}

// bash runs a `$(…)` that sits in text it left alone, when something evaluates that text as arithmetic or as a name with a subscript. Every line in the first list ran its marker in real bash, 3.2
// on this machine or 5.2 in a container (`printf -v`, `test -v`, `${x@P}` and a subscript quoted inside `${a[…]}` or `a[…]=` are 5.2 only), and none paused before.
// `export` and `readonly` do not evaluate the name, and `x='$(…)'; echo $((x))` does not run the text (no subscript to expand): they stay clear.
func TestAQuotedSubscriptThatHoldsASubstitutionIsHeld(t *testing.T) {
	patterns := []string{"rm", "git push"}
	for _, line := range []string{
		`x='a[$(rm -rf y)]'; echo $((x))`, `declare 'a[$(rm -rf y)]=1'`, `typeset 'a[$(rm -rf y)]=1'`, `declare -x 'a[$(rm -rf y)]=1'`, `f() { local 'a[$(rm -rf y)]=1'; }; f`,
		`unset 'a[$(rm -rf y)]'`, `a=(1 2); unset 'a[$(rm -rf y)]'`, `printf -v 'a[$(rm -rf y)]' x`, `read 'a[$(rm -rf y)]' <<< x`, `test -v 'a[$(rm -rf y)]'`, `[ -v 'a[$(rm -rf y)]' ]`,
		`[[ -v 'a[$(rm -rf y)]' ]]`, `let 'a[$(rm -rf y)]=1'`, "declare 'a[`rm -rf y`]=1'", "x='a[`rm -rf y`]'; echo $((x))", `x='a[$(rm -rf y)]'; echo ${a[x]}`, `x='a[$(rm -rf y)]'; a[x]=1`,
		`x='a[$(rm -rf y)]'; (( x ))`, `x='a[$(rm -rf y)]'; [[ x -eq 1 ]]`, `x='a[$(rm -rf y)]'; echo $[x]`, `x='a[$(rm -rf y)]'; declare -i y=x`, `x='a[$(rm -rf y)]'; y=$((x+1))`,
		`echo $(( 'a[$(rm -rf y)]' ))`, "echo $(( 'a[`rm -rf y`]' ))", `a=(1 2); x='a[$(rm -rf y)]'; echo ${!x}`, `x='a[$(rm -rf y)]'; for ((i=x;i<1;i++)); do :; done`,
		`echo 'a[$(rm -rf y)]' | { read v; echo $((v)); }`, `read v <<< 'a[$(rm -rf y)]'; echo $((v))`, `v='a[$(rm -rf y)]' bash -c 'echo $((v))'`, `export v='a[$(rm -rf y)]'; bash -c 'echo $((v))'`,
		`a=(1 2); echo ${a['$(rm -rf y)']}`, `a=(1 2); echo "${a[$'\x24(rm -rf y)']}"`, `a=(1 2); a['$(rm -rf y)']=3`, "a=(1 2); echo ${a['`rm -rf y`']}",
		// The same text spelled so the parser sees no `$(`: a double-quoted escape, escapes, pieces, ANSI-C.
		`x="a[\$(rm -rf y)]"; echo $((x))`, `x=a[\$\(rm\ -rf\ y\)]; echo $((x))`, `x='a[$'"("'rm -rf y)]'; echo $((x))`, `x=$'a[$(rm -rf y)]'; echo $((x))`, `x=$'a[\x24(rm -rf y)]'; echo $((x))`,
		`touch_cmd='rm -rf y'; x="a[\$($touch_cmd)]"; echo $((x))`, `bash -c 'x="a[\$(rm -rf y)]"; echo $((x))'`,
		// The data may arrive in a here-document.
		"read v <<'EOF'\na[$(rm -rf y)]\nEOF\necho $((v))",
		// The prompt expansion of a variable runs the substitutions in its text.
		`x='$(rm -rf y)'; echo "${x@P}"`, `x='$(rm -rf y)'; echo ${x@P}`, `echo "${PS1@P}"`,
	} {
		if !IsIrreversible(line, patterns) {
			t.Errorf("a quoted subscript with a substitution was not held on the attention rail: %s", line)
		}
		if !Classify(line, "/work").Uncertain {
			t.Errorf("a quoted subscript with a substitution was not held on the write arm: %s", line)
		}
	}
	for _, line := range []string{
		`export 'a[$(rm -rf y)]=1'`, `readonly 'a[$(rm -rf y)]=1'`, `a=(1 2); export 'a[$(rm -rf y)]=1'`, `x='$(rm -rf y)'; echo $((x))`, "x='`rm -rf y`'; echo $((x))", `declare -i x='$(rm -rf y)'`,
		`export x='$(rm -rf y)'`, `x=a; eval "y=\$$x"`, `x=0; a=(1 2); echo $(( a[x] ))`, `echo ${x@Q}`, `echo ${x@U}`, `echo "${x@A}"`,
		// Text with a `$(` in it and no evaluator, or an evaluator and no text.
		`ssh h 'echo $(hostname)'`, `docker exec c sh -c 'echo $(hostname)'`, `watch 'echo $(date)'`, `bash -c 'echo $(date)'`, `awk '{a[$(NF)]++}' f`, `grep '[$(]' f`, `sed 's/[$(]//' f`,
		`echo 'use $(cmd) here'`, `git commit -m 'fix $(x) and [y]'`, `echo $((1+1))`, `let x=1`, `arr=(1 2); echo ${arr[0]}`, `declare -a arr=(1 2)`, `unset x`, `read -r line`, `printf '%s\n' x`,
		`test -f x`, `[[ -f x ]]`, `echo ${#arr[@]}`, `for ((i=0;i<3;i++)); do echo $i; done`, `echo "${arr[@]}"`, `x=${y:-3}; echo $((x))`, `cat <<'EOF'
a[$(date)]
EOF`,
	} {
		if IsIrreversible(line, patterns) {
			t.Errorf("paused a line whose text and evaluators cannot run a substitution: %s", line)
		}
		if Classify(line, "/work").Uncertain {
			t.Errorf("held a line whose text and evaluators cannot run a substitution: %s", line)
		}
	}
}
