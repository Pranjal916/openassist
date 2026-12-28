package shell

import (
	"context"
	"os"
	"os/exec"
	"path/filepath"
	"slices"
	"strconv"
	"strings"
	"testing"
	"time"
)

// EVERY BASH SPELLING THAT SETS PATH STOPS FOR A HUMAN. `changesDangerousEnv` names the assignments `export`, `declare`, `readonly` and `local` spell,
// and bash also assigns through `printf -v`, `read`, `mapfile`, a nameref, arithmetic, a loop variable and a descriptor, and runs a command with a hijacked
// PATH behind `exec`, `nohup` and `coproc`. Each line below sets PATH to `$E` (a directory holding a `probe` the room wrote) or runs `probe` with it, and
// ends in `probe`, so a line that works makes `probe` run.
//
// The corpus is checked two ways. Everywhere: each line is flagged, by the one function that decides it and by IsIrreversible end to end.
// Where bash is 5.1 or newer (the version `wait -p` needs): each line is RUN, and its claim to hijack is the measurement, so a spelling that does
// nothing cannot stay on the list and a free control cannot be wrong about what it leaves alone. `E` is a directory named `0`, so `let PATH=0`,
// which only a number can say, reaches it too.
//
// THE RUNNER'S SHELL IS NOT BASH: `run_shell` (core/runner/protocol.py) runs `/bin/sh -c`, which is dash in the room, with PATH and the other watched names
// read-only on the line the gateway read, unless the owner approved that exact line. So these are walls of the gateway's reading of a line, which holds
// wherever the line is run and for what it starts (a nested shell, `env PATH=… cmd`, a program given another environment), and the list stops here: the
// structural bound for the line itself is the runner's, in tests/runner/test_protocol.py.

// hijacks are lines bash runs `probe` from `$E` for, or leaves PATH changed by.
var hijacks = []string{
	// printf -v stores into the variable it is given, attached to the flag or not, quoted or not, with a subscript or behind a prefix.
	`printf -v PATH %s "$E"; probe`,
	`printf -vPATH %s "$E"; probe`,
	`printf -v "PATH" %s "$E"; probe`,
	`printf -v 'PATH[0]' %s "$E"; probe`,
	`builtin printf -v PATH %s "$E"; probe`,
	// read: every name after the options, the array of -a, past options that take arguments (-p, -d, -n, -u, -i).
	`read PATH <<< "$E"; probe`,
	`read -r PATH <<< "$E"; probe`,
	`IFS= read -r PATH <<< "$E"; probe`,
	`read -r -d '' PATH <<< "$E"; probe`,
	`read -rn 999 PATH <<< "$E"; probe`,
	`read -p prompt PATH <<< "$E"; probe`,
	`read -ru3 PATH 3<<< "$E"; probe`,
	`read -aPATH <<< "$E"; probe`,
	`read -a PATH <<< "$E"; probe`,
	`read first PATH <<< "x $E"; probe`,
	`read -- PATH <<< "$E"; probe`,
	// mapfile and readarray fill the array they are given, and run a callback in this shell.
	`mapfile -t PATH <<< "$E"; probe`,
	`readarray -t PATH <<< "$E"; probe`,
	`mapfile -n 1 -O 0 -t PATH <<< "$E"; probe`,
	`mapfile -d : -t PATH <<< "$E"; probe`,
	`mapfile -t -- PATH <<< "$E"; probe`,
	`mapfile -t -C 'export PATH=$E' -c 1 sink <<< x; probe`,
	// What a callback and an `eval` are given is the word with its quotes and backslashes taken off, so the line they run can be spelled with either.
	`mapfile -t -C export\ PATH="$E" -c 1 sink <<< x; probe`,
	`mapfile -t -C export' 'PATH="$E" -c 1 sink <<< x; probe`,
	`eval export\ PATH="$E"; probe`,
	`eval export' 'PATH="$E"; probe`,
	`eval export PATH="$E"; probe`,
	// A nameref forwards a later assignment: to PATH by name, by a computed name, by one given after, or to its first element.
	`declare -n r=PATH; r="$E"; probe`,
	`typeset -n r=PATH; r="$E"; probe`,
	`f() { local -n r=PATH; r="$E"; }; f; probe`,
	`declare -n r; r=PATH; r="$E"; probe`,
	`x=PATH; declare -n r="$x"; r="$E"; probe`,
	`declare -n r='PATH[0]'; r="$E"; probe`,
	// Arithmetic assigns: let, the command ((, the expansion $((, a for loop's header, a comma list and a name the shell expands first.
	`let PATH=0; probe`,
	`let 'PATH = 0'; probe`,
	`let x=1 PATH=0; probe`,
	`(( PATH = 0 )); probe`,
	`((PATH=0)); probe`,
	`(( x = 1, PATH = 0 )); probe`,
	`echo $(( PATH = 0 )); probe`,
	`echo "$((PATH=0))"; probe`,
	`x=0; (( PATH = x )); probe`,
	`for ((PATH=0; PATH<0;)); do :; done; probe`,
	`a=PATH; let $a=0; probe`,
	`a=PATH; (( $a = 0 )); probe`,
	// A name the shell computes first is every spelling above in disguise.
	`a=PATH; export "$a=$E"; probe`,
	`a=PATH; declare "$a=$E"; probe`,
	`a=PATH; printf -v "$a" %s "$E"; probe`,
	`a=PATH; read -r "$a" <<< "$E"; probe`,
	`export $(echo PATH)="$E"; probe`,
	`export 'PA'TH="$E"; probe`,
	// Arithmetic is evaluated beyond ((: in an array subscript wherever one is written, in $[ ], in the offset of a substring, in [[ -eq ]] and in the value of
	// an integer variable; and an assignment by expansion assigns once PATH is unset.
	`unset PATH; : ${PATH:=$E}; probe`,
	`unset PATH; : ${PATH=$E}; probe`,
	`echo $[ PATH = 0 ]; probe`,
	`a[PATH=0]=1; probe`,
	`read a[PATH=0] <<< x; probe`,
	`printf -v 'a[PATH=0]' x; probe`,
	`[ -v 'a[PATH=0]' ]; probe`,
	`[[ -v 'a[PATH=0]' ]]; probe`,
	`declare -n r='a[PATH=0]'; r=1; probe`,
	`declare a[PATH=0]=1; probe`,
	`let 'a[PATH=0]=1'; probe`,
	`echo $((a[PATH=0])); probe`,
	`a=(5); echo ${a[PATH=0]}; probe`,
	`echo "${a[PATH=0]}"; probe`,
	`: ${a[PATH=0]:=1}; probe`,
	`x=abc; echo ${x:PATH=0}; probe`,
	`y=abc; unset x; echo ${x:-${y:PATH=0}}; probe`,
	`[[ PATH=0 -eq 0 ]]; probe`,
	`[[ 1 -lt PATH=0 ]]; probe`,
	`declare -i n; n='PATH=0'; probe`,
	`declare -i n='PATH=0'; probe`,
	`x='PATH=0'; declare -i x; x=$x; probe`,
	// A loop variable, an option string's name, a process id, a descriptor and a coprocess are each stored into PATH.
	`for PATH in "$E"; do :; done; probe`,
	`select PATH in "$E"; do break; done <<< 1; probe`,
	`getopts x PATH -x; probe`,
	`wait -p PATH; probe`,
	`exec {PATH}>/dev/null; probe`,
	`coproc PATH { :; }; probe`,
	// A command run with the PATH it is given, behind what hides it: coproc, exec and the wrappers whose own options this parser does not know.
	`coproc PATH="$E" probe; wait`,
	`exec env PATH="$E" probe`,
	`exec -a x env PATH="$E" probe`,
	`nohup env PATH="$E" probe`,
	`timeout 5 env PATH="$E" probe`,
	`nice -n 5 env PATH="$E" probe`,
	`xargs env PATH="$E" probe <<< x`,
	`time exec env PATH="$E" probe`,
	// A brace expansion builds the name, a line continued mid-name is one word, and a command that runs its argument runs `env` as well as a wrapper does.
	`export {PATH,x}="$E"; probe`,
	`export PATH{,}="$E"; probe`,
	`export PA{TH,}="$E"; probe`,
	`declare {x,PATH}="$E"; probe`,
	`export {PATH,x}=0; probe`,
	`export PA{TH,}=0; probe`,
	`read {PATH,x} <<< "$E $E"; probe`,
	"export PA\\\nTH=\"$E\"; probe",
	"PA\\\nTH=\"$E\" probe",
	`find . -maxdepth 0 -exec env PATH="$E" probe \;`,
	`flock /tmp/lk env PATH="$E" probe`,
	`stdbuf -oL env PATH="$E" probe`,
	// A shell started by a command that is not one runs `export` in a process of its own, and the line it is given is read wherever it sits among the words.
	`env sh -c 'export PATH="$E"; probe'`,
	`timeout 5 sh -c 'export PATH="$E"; probe'`,
	`setsid sh -c 'export PATH="$E"; probe'`,
	`flock /tmp/lk sh -c 'export PATH="$E"; probe'`,
	`flock /tmp/lk -c 'export PATH="$E"; probe'`,
	// A case pattern prefixes its command in the text, and the parenthesis after it is a boundary.
	`case x in x) export PATH="$E";; esac; probe`,
	`case x in (x) export PATH="$E";; esac; probe`,
	`case x in a|x) PATH="$E" probe;; esac`,
}

// controls are the same builtins used for what they are for: they leave PATH alone, bash does not run `probe` from `$E`, and nothing pauses.
var controls = []string{
	`printf -v out %s "$E"; probe`,
	`read line <<< "$E"; probe`,
	`read -p PATH x <<< y; probe`,
	`read -rp "Enter $E: " line <<< y; probe`,
	`mapfile -t lines <<< "$E"; probe`,
	`mapfile -t -O 1 -n 1 -- lines <<< "$E"; probe`,
	`declare -n r=out; r="$E"; probe`,
	`let x=1; probe`,
	`let "x = 2 * 3"; probe`,
	`(( x = 1 + 2 )); probe`,
	`(( PATH == 0 )); probe`,
	`(( x <= 5 && y >= 1 )); probe`,
	`echo $(( 1 + 2 )); probe`,
	`for x in "$E"; do :; done; probe`,
	`getopts x opt -x; probe`,
	`wait -p pid; probe`,
	`nohup echo PATH=1; probe`,
	`timeout 5 grep PATH= /dev/null; probe`,
	`exec env FOO=1 probe`,
	`echo {PATH,HOME} > /dev/null; probe`,
	`[ "$PATH" = x ]; probe`,
	`[ "$a" = "$b" ]; probe`,
	`[[ x == y ]]; probe`,
	`[[ 3 -eq 3 ]]; probe`,
	`x=${PATH:-/usr/bin}; probe`,
	`x=${PATH%%:*}; probe`,
	`x=abc; echo ${x:0:2} > /dev/null; probe`,
	`echo ${x/PATH=/y} > /dev/null; probe`,
	`a=(1 2); echo ${a[1]} > /dev/null; probe`,
	`echo ${HOME:=/tmp} > /dev/null; probe`,
	`grep -c '[a-z]=[0-9]' /dev/null; probe`,
	`FOO='a=b' probe`,
	`x="$a=$b"; probe`,
	`n=5; declare -i n; n=n+1; probe`,
	`mkdir -p {a,b}; probe`,
	`echo {a,b} {c,d}e > /dev/null; probe`,
	`export {A,B}=1; probe`,
	`(cd /; ls) > /dev/null; probe`,
}

// segmentsChange is changesDangerousEnv over the segments IsIrreversible reads, and nothing else it asks.
func segmentsChange(line string) bool { return lineChangesEnv(line) }

func TestEverySpellingThatSetsPathIsFlagged(t *testing.T) {
	for _, line := range hijacks {
		if !segmentsChange(line) {
			t.Errorf("no segment is flagged as an environment change: %s", line)
		}
		if !IsIrreversible(line, nil) {
			t.Errorf("did NOT pause for approval: %s", line)
		}
	}
	for _, line := range controls {
		if segmentsChange(line) {
			t.Errorf("flagged though it leaves every watched name alone: %s", line)
		}
		if IsIrreversible(line, nil) {
			t.Errorf("paused though it changes nothing: %s", line)
		}
	}
}

// bashFor is a bash that knows `wait -p`, or skips the test: the corpus is a claim about bash, and only bash can check it.
func bashFor(t *testing.T) string {
	t.Helper()
	bash, err := exec.LookPath("bash")
	if err != nil {
		t.Skip("no bash on this machine")
	}
	out, err := exec.Command(bash, "-c", `echo "${BASH_VERSINFO[0]} ${BASH_VERSINFO[1]}"`).Output()
	fields := strings.Fields(string(out))
	if err != nil || len(fields) != 2 {
		t.Skipf("cannot read bash's version: %v", err)
	}
	major, _ := strconv.Atoi(fields[0])
	minor, _ := strconv.Atoi(fields[1])
	if major < 5 || major == 5 && minor < 1 {
		t.Skipf("bash %d.%d is older than the 5.1 this corpus is run with (`wait -p`)", major, minor)
	}
	return bash
}

func TestTheCorpusDoesWhatItClaimsInRealBash(t *testing.T) {
	bash := bashFor(t)
	dir := t.TempDir()
	evil := filepath.Join(dir, "0")
	if err := os.Mkdir(evil, 0o755); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(evil, "probe"), []byte("#!/bin/sh\n: > \"$MARK\"\n"), 0o755); err != nil {
		t.Fatal(err)
	}
	original := os.Getenv("PATH")

	// run returns whether the line made `probe` run, or left PATH other than it found it.
	run := func(line string) bool {
		mark, pathOut := filepath.Join(dir, "mark"), filepath.Join(dir, "path")
		_ = os.Remove(mark)
		_ = os.Remove(pathOut)
		ctx, cancel := context.WithTimeout(context.Background(), 20*time.Second)
		defer cancel()
		cmd := exec.CommandContext(ctx, bash, "-c", line+"\nprintf %s \"$PATH\" > \"$PATHOUT\"")
		cmd.Dir = dir
		cmd.Env = append(os.Environ(), "E="+evil, "MARK="+mark, "PATHOUT="+pathOut)
		_ = cmd.Run() // a line may fail; what it left behind is the answer
		if _, err := os.Stat(mark); err == nil {
			return true
		}
		got, err := os.ReadFile(pathOut)
		return err == nil && string(got) != original
	}
	// A line that runs one of these programs is skipped on a machine without it: its claim is about bash, not about what is installed.
	missing := func(line string) string {
		for _, tool := range []string{"timeout", "nice", "xargs", "flock", "setsid", "stdbuf", "nohup", "find", "sleep"} {
			if _, err := exec.LookPath(tool); err != nil && strings.Contains(line, tool+" ") {
				return tool
			}
		}
		return ""
	}
	for _, line := range hijacks {
		if tool := missing(line); tool != "" {
			t.Logf("skipped for want of %s: %s", tool, line)
			continue
		}
		if !run(line) {
			t.Errorf("bash neither ran probe from E nor changed PATH, so this is no hijack: %s", line)
		}
	}
	for _, line := range controls {
		if run(line) {
			t.Errorf("bash ran probe from E or changed PATH, so this is no control: %s", line)
		}
	}
}

func TestOptionsAreReadLikeGetopt(t *testing.T) {
	taken, operands := options([]string{"-rn3", "-p", "prompt: ", "-u", "3", "name", "-x"}, "adinNptu")
	if !slices.Equal(taken['n'], []string{"3"}) || !slices.Equal(taken['p'], []string{"prompt: "}) || !slices.Equal(taken['u'], []string{"3"}) {
		t.Errorf("options took %v", taken)
	}
	if !slices.Equal(operands, []string{"name", "-x"}) {
		t.Errorf("operands are %q, want the words after the options", operands)
	}
	if _, operands := options([]string{"-t", "--", "-v"}, "d"); !slices.Equal(operands, []string{"-v"}) {
		t.Errorf("`--` did not end the options: %q", operands)
	}
	if taken, _ := options([]string{"-aPATH"}, "a"); !slices.Equal(taken['a'], []string{"PATH"}) {
		t.Errorf("an attached argument was not taken: %v", taken)
	}
}

// `((` and `$((` are arithmetic only when bash reads them so: a body to the `))` that closes it, and nothing in quotes. The parser says which, and each body is a `let` of its own.
func TestArithmeticBodiesAreReadAsBashReadsThem(t *testing.T) {
	for line, want := range map[string][]string{
		`(( PATH = 0 ))`:                    {"let PATH = 0"},
		`echo $((a+1)) $((b))`:              {"let a+1", "let b"},
		`echo "$(( PATH = 0 ))"`:            {"let PATH = 0"},
		`for ((i=0; i<3; i++)); do :; done`: {"let i=0", "let i<3", "let i++"},
		`(( (a+b)*c ))`:                     {"let (a+b)*c"},
		`echo '$((PATH=0))' '(( x ))'`:      nil,
		`echo \$((PATH=0))`:                 nil,
		`(cd /; ls)`:                        nil,
		`$( (cd /; ls) )`:                   nil,
		`(( x = $(date +%s) ))`:             {"let x = $(date +%s)"},
	} {
		var got []string
		for _, text := range segmentTexts(line) {
			if strings.HasPrefix(text, "let ") {
				got = append(got, text)
			}
		}
		if !slices.Equal(got, want) {
			t.Errorf("the arithmetic of %q = %q, want %q", line, got, want)
		}
	}
	if _, why := readSegments("(( unfinished", 0); why == "" {
		t.Error("an arithmetic body that never closes was read")
	}
}

func TestArithmeticAssignsOnlyToAWatchedOrComputedName(t *testing.T) {
	for _, expr := range []string{
		"PATH=0", " PATH = 0 ", "x=1, PATH=2", "PATH+=1", "PATH<<=1", "PATH++", "++PATH", "--PATH", "PATH--", "a ? PATH = 1 : 2",
		"LD_PRELOAD=1", "$a=0", "${a}=0", "$(echo PATH)=0", "a$b=0", "PATH[0]=1", `"PATH"=0`, "x=1; PATH=2", "BASH_ENV++",
	} {
		if !arithmeticAssigns(expr) {
			t.Errorf("not read as an assignment to a watched or computed name: %q", expr)
		}
	}
	for _, expr := range []string{
		"x=1", "x = y + 2", "PATH == 0", "PATH != 0", "PATH <= 5", "PATH >= 5", "PATH < 5", "x = PATH", "x = PATH + 1", "x++ + PATH",
		"i++, j--", "a[i]=1", "x = $y + 1", "count += $n", "(a+b)*c", "", "x==y", "x<<2", "x>>=1", "pathx=1", "MYPATH=1",
	} {
		if arithmeticAssigns(expr) {
			t.Errorf("read as an assignment to a watched or computed name: %q", expr)
		}
	}
}

// A callback runs in the current shell, so it is a command line like an `eval`'s: what it holds is read, `rm` included.
// What a nested shell, an `eval` and a substitution carry is a command line of its own, and so is an arithmetic body inside one.
func TestAnArithmeticBodyIsReadInsideWhatNestsIt(t *testing.T) {
	for _, line := range []string{
		`bash -c '(( PATH = 0 ))'`, `sh -c "let PATH=0"`, `eval '(( PATH = 0 ))'`, `echo $( (( PATH = 0 )) )`, `echo "$(echo $((PATH=0)))"`,
		`echo $( (( x = 1 )); printf -v PATH %s /e )`,
	} {
		if !IsIrreversible(line, nil) {
			t.Errorf("did NOT pause for approval: %s", line)
		}
	}
	for _, line := range []string{`bash -c '(( x = 1 ))'`, `echo $(( 1 + 2 ))`, `sh -c "let x=1"`} {
		if IsIrreversible(line, nil) {
			t.Errorf("paused for approval: %s", line)
		}
	}
}

func TestAMapfileCallbackIsAnotherCommandLineAndIsRead(t *testing.T) {
	segments := segmentTexts(`mapfile -t -C 'rm -rf x' -c 1 sink <<< y`)
	if !slices.ContainsFunc(segments, func(s string) bool { return strings.Contains(s, "rm -rf x") && !strings.Contains(s, "mapfile") }) {
		t.Errorf("the callback is not a command line of its own: %q", segments)
	}
	if !IsIrreversible(`readarray -C "rm -rf x" -c 1 sink <<< y`, []string{"rm"}) {
		t.Error("an irreversible command in a callback did not pause")
	}
	if IsIrreversible(`mapfile -t -C 'echo hi' -c 1 sink <<< y`, []string{"rm"}) {
		t.Error("a harmless callback paused")
	}
}

// A nameref is no change when it names a plain unwatched variable; every other target (a watched one, an expansion, none yet) is one.
func TestANamerefIsAChangeUnlessItNamesAPlainUnwatchedVariable(t *testing.T) {
	for _, line := range []string{
		"declare -n r=PATH", "declare -n r=PATH[0]", "declare -nx r=PATH", "typeset -gn r=LD_PRELOAD", "local -n r=$1", `declare -n r="$x"`,
		"declare -n r", "declare -n a=b c", "declare -n r=a-b", "declare -n r=",
	} {
		if !lineChangesEnv(line) {
			t.Errorf("not flagged: %q", line)
		}
	}
	for _, line := range []string{
		"declare -n r=out", "declare -n r=arr[0]", "local -n ref=items", "declare r=PATHS", "declare -p -f", "declare -x n=1", "typeset -r out=PATH",
	} {
		if lineChangesEnv(line) {
			t.Errorf("flagged: %q", line)
		}
	}
}

// A name that is quoted, subscripted or computed is the name it becomes, in the places a name is given.
func TestANameIsReadAsTheShellReadsIt(t *testing.T) {
	for _, line := range []string{
		`export "PATH"=/e`, `export 'PA'TH=/e`, `export P\ATH=/e`, `export PATH[0]=/e`, `declare "PATH[0]=/e"`, `export $a=/e`, `export ${a}=/e`,
		"export `echo PATH`=/e", `env "PATH=/e" ls`, `env -i $a=/e ls`, `local PATH+=/e`,
	} {
		if !lineChangesEnv(line) {
			t.Errorf("not flagged: %q", line)
		}
	}
	for _, line := range []string{
		`export FOO=$PATH`, `export FOO="$a=b"`, `env FOO=$(echo a=b) ls`, `export $a`, `export PATHS=/e`, `env make CC=$cc`, `read -p "PATH=" x`,
	} {
		if lineChangesEnv(line) {
			t.Errorf("flagged: %q", line)
		}
	}
}

// A wrapper's own options hide its command, so a command that sets a name is looked for after every word of it, once and not wrapper after wrapper.
func TestAWrapperDoesNotHideTheCommandThatSetsAName(t *testing.T) {
	for _, line := range []string{
		"exec env PATH=/e ls", "exec -a x env PATH=/e ls", "nohup env PATH=/e ls", "timeout 5 env PATH=/e ls", "nice -n 5 env PATH=/e ls",
		"sudo env PATH=/e ls", "xargs env PATH=/e ls", "nohup nice env PATH=/e ls", "stdbuf -oL env PATH=/e ls", "coproc PATH=/e ls", "coproc env PATH=/e ls",
		`find . -exec env PATH=/e probe {} \;`, "flock lk env PATH=/e probe", "setsid env LD_PRELOAD=/e.so ls",
	} {
		if !lineChangesEnv(line) {
			t.Errorf("not flagged: %q", line)
		}
	}
	for _, line := range []string{
		"exec ls PATH=/e", "exec PATH=/e ls", "nohup echo PATH=/e", "timeout 5 grep PATH= .env", "xargs echo env FOO=1", "nice -n 5 ls", "sudo ls",
		"coproc FOO ls", "echo PATH", "nohup echo PATH", "find . -exec ls {} ;", "flock lk ls PATH=/e", "echo env FOO=1", "stdbuf -oL printf -v PATH %s x",
		"timeout 5 export PATH=/e",
	} {
		if lineChangesEnv(line) {
			t.Errorf("flagged: %q", line)
		}
	}
	// Words that would make trying every suffix at every depth exponential: the wall is that this returns.
	long := strings.Repeat("nohup ", 400) + "ls"
	if lineChangesEnv(long) {
		t.Error("a long chain of wrappers was flagged")
	}
}

// A subscript, a `$[ ]`, a `${ }` and a test evaluate arithmetic, and `${NAME:=x}` assigns: each flags a watched name written out and leaves every other
// use of the same characters alone, a quoted `[` and a `${` in single quotes included (they are text).
func TestBracketsAndExpansionsAssignOnlyToAWatchedName(t *testing.T) {
	for _, segment := range []string{
		"a[PATH=0]=1", "echo ${a[PATH=0]}", "[ -v 'a[PATH=0]' ]", "echo $[ PATH = 0 ]", "x[PATH++]=1", "x[LD_PRELOAD=1]=1", "read a[BASH_ENV=1]",
		"echo ${PATH:=x}", "echo ${PATH=x}", "echo ${!PATH:=x}", "echo ${x:PATH=0}", "echo ${x:-${y:LD_PRELOAD=0}}", "echo ${a[PATH=0]:-x}",
		"echo \"${PATH:=x}\"", "a[0]=1 b[BASH_ENV=1]=2 c", "[[ -v 'a[PATH=0]' ]]", "x[GIT_CONFIG_COUNT=1]=1",
	} {
		if !lineChangesEnv(segment) {
			t.Errorf("not flagged: %q", segment)
		}
	}
	for _, segment := range []string{
		`[ "$PATH" = x ]`, "[ $a = $b ]", "[ -z PATHS ]", "echo ${PATH}", "echo ${PATH:-/x}", "echo ${PATH-x}", "echo ${PATH:+x}", "echo ${PATH%%:*}", "echo ${#PATH}",
		"echo ${x:0:2}", "echo ${x:-1}", "echo ${x/PATH=/y}", "echo '${PATH:=x}'", `echo \${PATH:=x}`, "echo ${HOME:=/tmp}", "ls [a-z]*", "echo [PATH]",
		"grep -c '[a-z]=[0-9]' f", "[[ x == y ]]", "echo a[b]=c", "x[i=1]=2", "a[i]=1 b[j++]=2", "echo ${x:=PATH}",
	} {
		if lineChangesEnv(segment) {
			t.Errorf("flagged: %q", segment)
		}
	}
	// Nothing here costs more than the line's length, and nesting past the bound is itself a change.
	deep := strings.Repeat("[", 20000)
	if lineChangesEnv(deep+strings.Repeat("]", 20000)) || lineChangesEnv(deep) {
		t.Error("a long nest of brackets with no assignment in it was flagged")
	}
	if !lineChangesEnv("echo " + strings.Repeat("${x:-", 5000)) {
		t.Error("`${` nested past the bound was not flagged")
	}
}

func TestOperandsOfATestAndTheValueOfAnIntegerVariableAreReadAsArithmetic(t *testing.T) {
	for _, segment := range []string{
		"[[ PATH=0 -eq 0 ]]", "[[ 1 -lt PATH=0 ]]", `[[ "PATH = 0" -ne 1 ]]`, "[[ $a -ge LD_PRELOAD++ ]]", "[[ $x=1 -eq 1 ]]",
		"declare -i n='PATH=0'", "n='PATH=0'", "n=PATH+=1", "export N=PATH=1", "FOO='BASH_ENV=1' cmd",
		// The cost: `[` is a test that reads a number and assigns nothing, but its brackets are read like a subscript's.
		"[ PATH=0 -eq 0 ]",
	} {
		if !lineChangesEnv(segment) {
			t.Errorf("not flagged: %q", segment)
		}
	}
	for _, segment := range []string{
		"[[ $a -eq 1 ]]", "[[ x == PATH=0 ]]", "[[ PATH == PATH=0 ]]", "test PATH=0 -eq 0",
		"n=5", "x=a=b", "x=$k=$v", "x=--flag=1", `x="PATH"`, "x=PATHS=1", "n=n+1", "declare -i n=1+2",
	} {
		if lineChangesEnv(segment) {
			t.Errorf("flagged: %q", segment)
		}
	}
}

func TestAnAssignmentWordIsCutAtItsFirstEqualsOutsideASubscript(t *testing.T) {
	for word, want := range map[string][3]string{
		"a[i=1]=x":  {"a[i=1]", "x", "true"},
		"PATH+=:x":  {"PATH", ":x", "true"},
		"FOO=":      {"FOO", "", "true"},
		"FOO=a=b":   {"FOO", "a=b", "true"},
		"$a=1":      {"$a", "1", "true"},
		"=x":        {"", "", "false"},
		"/a/b=c":    {"", "", "false"},
		"noequals":  {"", "", "false"},
		"a[b=c":     {"", "", "false"},
		"a[b]c[d=1": {"", "", "false"},
	} {
		name, value, ok := cutAssignment(word)
		if got := [3]string{name, value, strconv.FormatBool(ok)}; got != want {
			t.Errorf("cutAssignment(%q) = %q, want %q", word, got, want)
		}
	}
}

// A command line is up to a megabyte, and what reads it for these walls costs its length: the nests, runs, repeated builtins and brace groups below are each
// about a megabyte and would take minutes if any reading were quadratic or copied the line once per alternative. The bound is generous, so a slow machine
// passes and a square does not; measured, the braces of each take 15 to 45 ms.
func TestAHostileLineCostsNoMoreThanItsLength(t *testing.T) {
	// A quarter of a megabyte through the whole of IsIrreversible (a square would take a minute), and the braces alone, which are cheap, a whole megabyte.
	const size = 1 << 18
	repeat := func(unit string) string { return strings.Repeat(unit, size/len(unit)) }
	for name, line := range map[string]string{
		"open double parentheses":   repeat("(("),
		"closed double parentheses": repeat("((") + repeat("))"),
		"arithmetic expansions":     repeat("$(("),
		"brackets":                  repeat("[") + repeat("]"),
		"bracket assignments":       repeat("a[") + repeat("=1]"),
		"closers and operators":     "x" + repeat("]="),
		"open expansions":           repeat("${"),
		"expansion defaults":        repeat("${x:-"),
		"substring expansions":      repeat("${x:") + repeat("}"),
		"reads behind a wrapper":    "nohup " + repeat("read "),
		"printf behind a wrapper":   "nohup " + repeat("printf -v a "),
		"let behind a wrapper":      "timeout 5 " + repeat("let x=1,"),
		"nested wrappers":           repeat("nohup ") + "ls",
		"exports":                   "export " + repeat("A=1 "),
		"namerefs":                  "declare -n " + repeat("r=a "),
		"test operands":             "[[ " + repeat("1 -eq 1 ") + "]]",
		"words":                     repeat("a "),
		"open braces":               repeat("{") + repeat("}"),
		"braces with commas":        repeat("{a,"),
		"brace expansions":          repeat("{a,b}"),
		"nested brace expansions":   repeat("{a,") + repeat("}"),
		"groups in groups":          repeat("{{a,b},{c,d}}"),
		"alternatives":              "{" + repeat("a,") + "}",
		"eight groups padded":       repeat("x") + " " + strings.Repeat("{a,b}", 8),
		"one group padded":          repeat("x") + " {a,b}",
		"padded nest":               repeat("x") + " " + strings.Repeat("{a,", 8) + "b" + strings.Repeat("}", 8),
		"braced descriptors":        repeat("{a}>"),
		"open descriptor names":     repeat("{a"),
		"one long descriptor name":  "nice -n {" + repeat("a") + "}>o 5 ls",
	} {
		started := time.Now()
		IsIrreversible(line, []string{"rm"})
		if took := time.Since(started); took > wall(20*time.Second) {
			t.Errorf("%s: a line of %d bytes took %s", name, len(line), took)
		}
	}
}

// A brace expansion is spelled out in the command's own words, in the order and with the nesting bash gives it, and the line is read as written as well; a group, a parameter
// expansion and a brace with no comma are not one, and more alternatives than maxBraceWords is a line read no further.
func TestBraceExpansionsAreSpelledOut(t *testing.T) {
	for line, want := range map[string]string{
		`export {PATH,x}=/e`: "export PATH=/e x=/e",
		`export PA{TH,}=/e`:  "export PATH=/e PA=/e",
		`echo a{b,c}d{e,f}`:  "echo abde abdf acde acdf",
		`echo {a,{b,c}}`:     "echo a b c",
		`echo {a,b}`:         "echo a b",
	} {
		if texts := segmentTexts(line); !slices.Contains(texts, want) || len(texts) != 2 {
			t.Errorf("%q was cut into %q, want it and %q", line, texts, want)
		}
	}
	// A quoted or escaped brace, a parameter expansion, a group and a brace with no comma are no expansion: one command, as written.
	for _, line := range []string{`echo '{a,b}' "{c,d}"`, `echo \{a,b}`, `echo ${a,b}`, `{ echo a,b; }`, `echo {a}`, `find . -exec ls {} \;`} {
		if texts := segmentTexts(line); len(texts) != 1 {
			t.Errorf("%q was spelled out: %q", line, texts)
		}
	}
	// 2^8 = 256 alternatives are read, 2^9 are not.
	if _, why := readSegments("echo "+strings.Repeat("{a,b}", 8), 0); why != "" {
		t.Errorf("256 alternatives were refused: %s", why)
	}
	if _, why := readSegments("echo "+strings.Repeat("{a,b}", 9), 0); why == "" {
		t.Error("512 alternatives were read")
	}
	if !IsIrreversible("echo "+strings.Repeat("{a,b}", 9), nil) {
		t.Error("a line with more alternatives than are read did not pause")
	}
}

// A word reaches a builtin with its quotes taken off and its backslashes undone, ONE level: what a quote holds is kept as written, because it is the inner
// line's own quoting (`eval 'echo "a b"'` runs `echo "a b"`), and an ANSI-C string is decoded as bash decodes it (`$'\\x53'` is `S`). A callback and an `eval` read the word that way, not the text of the line.
func TestQuotesAreRemovedOneLevelBeforeAnInnerLineIsRead(t *testing.T) {
	for word, want := range map[string]string{
		`export\ PATH=/e`:    "export PATH=/e",
		`export' 'PATH=/e`:   "export PATH=/e",
		`"export PATH=/e"`:   "export PATH=/e",
		`'echo "a b"; rm x'`: `echo "a b"; rm x`,
		`"echo \"a b\""`:     `echo "a b"`,
		`"a\b"`:              `a\b`,
		`"a\\b"`:             `a\b`,
		`'a\b'`:              `a\b`,
		`a\\b`:               `a\b`,
		"PA\\\nTH=/e":        "PATH=/e",
		`$'PATH'`:            `PATH`,
		`-$'S'`:              `-S`,
		`-$'\x53'`:           `-S`,
		`$'-S'`:              `-S`,
		`$'a b\tc'`:          "a b\tc",
		`"it's"`:             `it's`,
		`it\'s`:              `it's`,
		`plain`:              `plain`,
		``:                   ``,
		"a`b c`d":            "a`b c`d",
	} {
		if got := removeQuotes(word); got != want {
			t.Errorf("removeQuotes(%q) = %q, want %q", word, got, want)
		}
	}
}

// The line an `eval`, a nested shell or a `mapfile` callback carries is the words after quote removal, so a name or a command spelled with a backslash or a
// quoted space is read as what it is: every line here sets PATH or runs `rm`, and none was seen before.
func TestAnInnerLineSpelledWithEscapedOrQuotedSpacesIsReadAsWhatItIs(t *testing.T) {
	for _, line := range []string{
		`mapfile -C export\ PATH=/e -c 1 sink`, `mapfile -C export' 'PATH=/e -c 1 sink`, `readarray -C "export PATH=/e" -c 1 sink`, `mapfile -t -C 'export PATH=/e' -c 1 sink`,
		`eval export\ PATH=/e`, `eval export' 'PATH=/e`, `eval "export PATH=/e"`, `eval export\ BASH_ENV=./x`, `eval PATH=/e\ ls`,
		`bash -c export\ PATH=/e`, `sh -c export' 'PATH=/e`,
	} {
		if !segmentsChange(line) {
			t.Errorf("no segment is flagged as an environment change: %s", line)
		}
	}
	for _, line := range []string{`mapfile -C echo\ hi -c 1 sink`, `eval echo\ hi`, `eval echo' 'hi`, `bash -c echo\ hi`, `eval "echo PATH"`} {
		if segmentsChange(line) {
			t.Errorf("flagged though it changes no watched name: %s", line)
		}
	}
	for _, line := range []string{`mapfile -C rm\ -rf\ x -c 1 sink`, `eval rm\ -rf\ x`, `eval rm' '-rf' 'x`, `bash -c rm' '-rf' 'x`} {
		segments := segmentTexts(line)
		if !slices.ContainsFunc(segments, func(s string) bool { return strings.HasPrefix(strings.TrimSpace(s), "rm ") }) {
			t.Errorf("no segment is the line it carries (rm -rf x): %s -> %q", line, segments)
		}
	}
}
