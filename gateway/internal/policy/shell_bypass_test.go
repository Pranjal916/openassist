package policy

import (
	"strings"
	"testing"
)

// THE LIVE PATH ASKS FOR THE LINES THAT BUILD A GIT OPTION. The strict reader decides nothing while `shell_reader` is `shadow`, so the spelling reader's rails are the
// ones that stand between these lines and a shell. Each string below is a reported one, verified there against real bash and git; the tests only hand the text to the policy.
var liveBypassLines = []string{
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
	// The same spellings with a payload no pattern of the policy names, so a hold is the reader's and not the pattern list's.
	`chroot / $SHELL -x -c ./evil`,
	`chroot / $SHELL --login -c ./evil`,
	`chroot / $SHELL -c[o] pipefail ./evil`,
	`chroot / $SHELL -[o]c pipefail ./evil`,
}

// The same class in spellings the issues do not list: the word built inside a nested line, a function's parameters, a substitution, a default.
var liveBypassVariants = []string{
	`bash -c 'a=(-c core.hooksPath=./h); git clone "${a[@]}" src d'`,
	`bash -c 'c=-c; git clone "$c$d" core.hooksPath=./h src d'`,
	`eval 'set -- -c core.hooksPath=./h; git clone "$@" src d'`,
	`f() { git clone "$@" src d; }; f -c core.hooksPath=./h`,
	`git clone "$(echo -c)" core.hooksPath=./h src d`,
	`git clone ${c:--c} core.hooksPath=./h src d`,
	`(c=-c; git clone "$c$d" core.hooksPath=./h src d)`,
	`c=-c; env git clone "$c$d" y z`,
	`c=-c; git fetch "$c$d" y z`,
	`c=-c; git submodule update "$c$d"`,
	// A command the strict reader pauses on, written ahead of the git line.
	`npm test; c=-c; git clone "$c"'' core.hooksPath=./h src d`,
	`gh issue view 12; c=-c; git clone "$c$d" core.hooksPath=./h src d`,
	`make; set -- -c core.hooksPath=./h; git clone "$@" src d`,
	`go version && for c in -c; do git clone "$c" core.hooksPath=./h src d; done`,
	`sort "$f"; a=(-c core.hooksPath=./h); git clone "${a[@]}" src d`,
	`docker ps; o=(--upload-pack); git fetch "$o" x`,
	`bash -c 'gh issue view 12; c=-c; git clone "$c$d" core.hooksPath=./h src d'`,
	// a built git word behind a brace expansion or a program the strict reader stops at, so that the verdict's first pause is not a git one.
	`c=-c; {git,clone} "$c$d" core.hooksPath=./h src d`,
	`c=-c; ionice git clone "$c$d" core.hooksPath=./h src d`,
	`c=-c; unbuffer git clone "$c$d" core.hooksPath=./h src d`,
	`c=-c; watch git clone "$c$d" core.hooksPath=./h src d`,
	`c=-c; caffeinate git clone "$c$d" core.hooksPath=./h src d`,
	`c=-c; npx git clone "$c$d" core.hooksPath=./h src d`,
	`c=-c; uv run git clone "$c$d" core.hooksPath=./h src d`,
	`c=-c; timeout -x 5 git clone "$c$d" core.hooksPath=./h src d`,
	`c=-c; eval "git clone $c$d core.hooksPath=./h src d"`,
	`c=-c; trap 'git clone "$c$d" core.hooksPath=./h src d' EXIT`,
	// A git word the strict reader could not read.
	`c=-c; git clone "${c//x/}" core.hooksPath=./h src d`,
	`c=-c; git clone "${c/#x}" core.hooksPath=./h src d`,
	`a=(-c core.hooksPath=./h); git clone "${a[@]//x/}" src d`,
	`c=-c; r=c; git clone "${!r}" core.hooksPath=./h src d`,
	// The shell's own options glued after the c, and a class of any option letter beside it.
	`chroot / $SHELL -cx ./evil`,
	`chroot / $SHELL -ce ./evil`,
	`chroot / $SHELL -ceu ./evil`,
	`chroot / $SHELL -ceuo pipefail ./evil`,
	`chroot / $SHELL -ceuo pipefail 'rm -rf x'`,
	`chroot / $SHELL -c[x] 'rm -rf x'`,
	`chroot / $SHELL -[x]c 'rm -rf x'`,
	`chroot / $SHELL -[e]c ./evil`,
	`chroot / $SHELL -c[e] ./evil`,
	`chroot / $SHELL -c[eu]o pipefail ./evil`,
	`doas -u me $SHELL -cx 'touch x'`,
	`strace $SHELL -cx 'touch x'`,
	`docker exec c $SHELL -cx 'touch x'`,
	`flock lk $SHELL -cx 'touch x'`,
}

func TestEveryBypassLineOfTheIssuesAsksUnderTheShippedPolicy(t *testing.T) {
	p := shippedPolicy(t)
	if p.ShellReader != ShellReaderShadow {
		t.Fatalf("shell_reader is %q: these walls hold the live path while the key is shadow", p.ShellReader)
	}
	for _, line := range append(append([]string{}, liveBypassLines...), liveBypassVariants...) {
		if d := p.Decide(strictShellCall(line)).Decision; d.Decision != DecisionNeedApproval {
			t.Errorf("%q: %s by %s, want need_approval", line, d.Decision, d.Rule)
		}
	}
}

// The answer is the spelling reader's and does not wait for the key: off, shadow and the pause dial are the same call to it.
func TestTheBypassLinesAskWhateverShellReaderSays(t *testing.T) {
	for _, mode := range []string{ShellReaderOff, ShellReaderShadow} {
		p := shippedPolicy(t)
		p.ShellReader = mode
		for _, line := range liveBypassLines {
			if d := p.Decide(strictShellCall(line)).Decision; d.Decision != DecisionNeedApproval {
				t.Errorf("shell_reader %q, %q: %s by %s, want need_approval", mode, line, d.Decision, d.Rule)
			}
		}
	}
}

// With nobody to ask a line nothing can read is refused, as every other unreadable effect is (ruleHold).
func TestTheBypassLinesAreRefusedWhenNobodyCanBeAsked(t *testing.T) {
	p := shippedPolicy(t)
	p.PauseIrreversible = false
	for _, line := range liveBypassLines {
		if d := p.Decide(strictShellCall(line)).Decision; d.Decision == DecisionAllow {
			t.Errorf("%q: allowed by %s with the pause dial off", line, d.Rule)
		}
	}
}

// A git line the spelling reader passed is held as an effect nobody can read, with a reason that names no word of the line.
func TestAGitBypassLineIsHeldAsAnEffectNobodyCanRead(t *testing.T) {
	p := shippedPolicy(t)
	for _, line := range []string{
		`c=-c; git clone "$c"'' core.hooksPath=./h src d`,
		`a=(-c core.hooksPath=./h); git clone "${a[@]}" src d`,
		`for c in -c; do git clone "$c" core.hooksPath=./h src d; done`,
		`set -- -c core.hooksPath=./h; git clone "$@" src d`,
		`c=-c; git clone "$c$d" core.hooksPath=./h src d`,
		`o=(--upload-pack); git fetch "$o" x`,
	} {
		d := p.Decide(strictShellCall(line)).Decision
		if d.Rule != RuleEffectNotUnderstood {
			t.Errorf("%q: decided by %s, want %s", line, d.Rule, RuleEffectNotUnderstood)
		}
		for _, word := range []string{"hooksPath", "upload-pack", "clone", "fetch"} {
			if strings.Contains(d.Reason, word) {
				t.Errorf("%q: the reason carries %q: %s", line, word, d.Reason)
			}
		}
	}
}

// What the spelling reader passes and the strict reader pauses for no reason this backstop names stays an allow: those lines are what the shadow rows count.
func TestOrdinaryLinesStillPassTheLivePath(t *testing.T) {
	p := shippedPolicy(t)
	for _, line := range []string{
		`ls`, `cat README.md`, `git status`, `git log --oneline -3`, `git diff HEAD~1 -- src`, `git clone https://example.test/r.git d`,
		`git pull origin "$b"`, `git clone "$url" "$dir"`, `b=main; git pull origin "$b"`, `find "$d" -type f`, `bash -c 'ls -la'`,
		// These stay allowed; the empty replacement is read now and no longer a failed read.
		`cd repo && git status`, `b=$(git branch --show-current); git log "$b"`, `for f in *.go; do git log --oneline -1 -- "$f"; done`, `n=5; git log -n "$n"`, `br=main; git diff "origin/$br"...HEAD`,
		`sha=$(git rev-parse HEAD); git show "$sha"`, `git diff ${1:-HEAD}`, `d=/work/repo; git -C "$d" status`, `msg="fix"; git commit -m "$msg"`, `git status "$@"`, `ls "$d"`, `cat "$f"`,
		`f=a.txt; cat "${f/.txt/}"`, `echo "${c//x/}"`, `git log "${b//x/}"`, `npm test; git clone "$url" "$dir"`, `chroot / ls`,
		// A wrapper the strict reader stops at, a trap that sets nothing, and sed and awk scripts that only read: what the strict reader's new pauses leave alone.
		`ionice git clone "$url" "$dir"`, `caffeinate git pull origin "$b"`, `x=1; npx git status "$x"`, `rg git "$d"`, `d=$(pwd); rg git "$d"`, `trap - EXIT`, `trap -l`,
		`sed -n 1,5p f`, `awk '{print $1}' f`, `awk '$1 > 5 {print $1}' f`,
	} {
		if d := p.Decide(strictShellCall(line)).Decision; d.Decision != DecisionAllow {
			t.Errorf("%q: %s by %s (%s), want allow", line, d.Decision, d.Rule, d.Reason)
		}
	}
}

// wget is a network program the destination classifier refuses by name, and it stays refused with an option that runs a command.
func TestWgetThatRunsACommandIsNotAllowed(t *testing.T) {
	p := shippedPolicy(t)
	for _, line := range []string{
		`wget --use-askpass=./x https://example.test/x`,
		`wget -e use_askpass=./x https://example.test/x`,
		`wget --execute=use_askpass=./x https://example.test/x`,
		`wget https://example.test/x`,
	} {
		if d := p.Decide(strictShellCall(line)).Decision; d.Decision == DecisionAllow {
			t.Errorf("%q: allowed by %s", line, d.Rule)
		}
	}
}
