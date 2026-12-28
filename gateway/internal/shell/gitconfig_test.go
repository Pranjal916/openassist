package shell

import "testing"

// git runs what its configuration names. Every line here ran its marker in real bash with git 2.54 (touch MK in the config value or the program it names, run in a scratch
// repository, in a pty where the program is a pager or an editor); none paused before.
func TestAGitConfigKeyThatRunsACommandIsHeld(t *testing.T) {
	for _, line := range []string{
		// The key on the command line, in every spelling git or a shell hands it over.
		`git -c "alias.x=!rm -rf y" x`, `git -c alias.x='!rm -rf y' x`, `git -C . -c alias.x='!rm -rf y' x`, `git -C "$d" -c "alias.x=!sh -c reboot" x`,
		`git -c core.sshCommand="sh -c reboot" fetch`, `git -c core.sshCommand='touch MK #' fetch ssh://h/x`, `git -c core.pager="sh -c reboot" log`, `git -c core.editor='touch MK; true' commit`,
		`git -c core.fsmonitor='touch MK; true' status`, `git -c credential.helper='!touch MK; true' credential fill`, `git -c diff.external='touch MK; true' diff`,
		`git -c core.hooksPath=hk commit`, `git -c gpg.program=x commit -S`, `git -c sequence.editor=x rebase -i HEAD~1`, `git -c include.path=evil.cfg x`, `git -c filter.f.clean=x add f`,
		`git -c merge.m.driver=x merge b`, `git -c difftool.d.cmd=x difftool`, `git -c core.askpass=x fetch`, `git -c http.proxy=x fetch`,
		`git -c user.name=a -c alias.x='!rm -rf y' x`, `git -c alias.x='!rm -rf y' -c user.name=a x`, `git --no-pager -c alias.x='!rm -rf y' x`, `git -c ALIAS.x='!rm -rf y' x`,
		`git -cALIAS.x='!rm -rf y' x`, `git -c 'alias.x=!rm -rf y' x`, `git -c alias.x='!rm -rf y' -C . x`, `git -C . -C . -c alias.x='!rm -rf y' x`,
		// `--config-env` names the key and the variable that holds the value.
		`EV='!touch MK' git --config-env=alias.x=EV x`, `EV='!touch MK' git --config-env alias.x=EV x`, `git --config-env 'alias.x=EV' x`, `git --config-env=core.sshCommand=EV fetch`,
		// A key the shell computes is no key anyone can ask the list about.
		`git -c "$k=$v" x`, `git -c "$kv" x`, `git -c "alias.$n=!rm -rf y" x`, "git -c `echo alias.x`='!rm' x", `k=alias.x; v='!touch MK'; git -c "$k=$v" x`, `git -c ${k}=1 x`,
		`git --config-env=$k=EV x`, `git --config-env "$k" x`,
		// A word the shell computes where an option or the subcommand stands may be `-c` or an alias.
		`x=-c; git $x 'alias.q=!rm -rf y' q`, `x=-c; git "$x" 'alias.q=!touch MK' q`, `git "$sub" x`, `git $opts status`, `git -C . "$sub" x`, `s=q; git -c 'alias.q=!touch MK' $s`,
		// git's own subcommand directory.
		`git --exec-path=./b xyz`, `git --exec-path=$PWD/b xyz`, `git -C . --exec-path=/tmp/b xyz`,
		// `git clone` takes its own configuration, written before the checkout (`-c core.hooksPath=./h` runs ./h/post-checkout during the clone), and a template directory carries hooks.
		`git clone -c core.hooksPath=./h src d`, `git clone --config=core.hooksPath=./h src d`, `git clone --config core.sshCommand='rm -rf y' git@h:x d`, `git clone -ccore.hooksPath=./h src d`,
		`git clone --conf=core.hooksPath=./h src d`, `git clone src d -c core.hooksPath=./h`, `git -C . clone -c core.hooksPath=./h src d`, `git clone -c "$kv" src d`, `git clone --config "$kv" src d`,
		`git clone -c user.name=a -c core.hooksPath=./h src d`, `git clone --template=./t src d`, `git clone --template ./t src d`, `git init --template=./t`,
		// safe.directory switches off git's check of who owns a repository, whose configuration is then read.
		`git -c safe.directory='*' status`, `git -c safe.directory="$PWD" status`, `git config --global --add safe.directory /w`,
		// An option whose value git runs: the program it reaches a remote with, the command it runs for each commit, tool or file.
		`git clone -u 'rm -rf y' src d`, `git clone -u./up src d`, `git clone --upload-pack='rm -rf y' src d`, `git clone --upload-pack 'rm' src d`, `git clone --upl=x src d`,
		`git fetch --upload-pack='rm -rf y' ../src`, `git fetch --upload-pack x origin`, `git fetch origin --upload-pack=x`, `git pull --upload-pack=x`, `git ls-remote --upload-pack=x origin`, `git ls-remote --exec=x origin`,
		`git push --receive-pack='rm -rf y' origin`, `git push --exec=x origin`, `git push origin --receive-pack=x`, `git archive --remote=h --exec=x HEAD`, `git archive --remote=h HEAD`, `git archive --exec x HEAD`,
		`git rebase -x 'rm -rf y' HEAD~1`, `git rebase --exec='rm -rf y' HEAD~1`, `git rebase --exec 'x' HEAD~1`, `git rebase -ix x HEAD~1`, `git rebase -i -x x HEAD~1`, `git rebase -xmake`,
		`git bisect run rm -rf y`, `git bisect run sh x.sh`, `git bisect --no-checkout run x`, `git submodule foreach 'rm -rf y'`, `git submodule --quiet foreach x`, `git submodule foreach --recursive x`,
		`git difftool -x 'rm -rf y'`, `git difftool --extcmd='rm -rf y'`, `git difftool --extcmd x`, `git difftool -xcmd`, `git mergetool --tool-cmd=x`,
		`git filter-branch --tree-filter 'rm -rf y' HEAD`, `git filter-branch --env-filter x HEAD`, `git filter-branch --index-filter x HEAD`, `git filter-branch --parent-filter x HEAD`,
		`git filter-branch --msg-filter x HEAD`, `git filter-branch --commit-filter x HEAD`, `git filter-branch --tag-name-filter x HEAD`, `git filter-branch --subdirectory-filter d HEAD`,
		`git filter-branch --setup x HEAD`, `git filter-branch -f --tree-filter x HEAD`, `git grep -O'rm -rf y' x`, `git grep --open-files-in-pager=x x`, `git grep -Ox x`, `git grep -n -Ox x`,
		`sudo git fetch --upload-pack=x origin`, `env FOO=1 git rebase -x x HEAD~1`, `xargs -n1 git submodule foreach x`, `git -C "$d" bisect run x`,
		// git's option parser takes an unambiguous prefix of a long option: `--ed` is `--edit` (the editor ran in real git), `--up` is a clone's `--upload-pack`, `--ex` a rebase's `--exec`, `--op` a grep's.
		`git config --ed`, `git config --edi`, `git config --global --ed`, `git config --edit --global`, `git config --fil=cfg alias.x '!rm -rf y'`, `git config --fil cfg alias.x '!rm -rf y'`,
		`git clone --up=x src d`, `git fetch --upl=x origin`, `git ls-remote --ex=x origin`, `git push --rec=x origin`, `git rebase --ex='rm -rf y' HEAD~1`, `git grep --op='rm -rf y #' x`,
		`git difftool --ex=x`, `git archive --re=x HEAD`,
		// A clone's `--config` is read from two letters on (`--co=`, `--con=`), and its `-c` anywhere in a cluster of short options, the rest of the cluster being the value (real git ran ./h/post-checkout for each).
		`git clone --co=core.hooksPath=./h src d`, `git clone --con=core.hooksPath=./h src d`, `git clone --conf=core.hooksPath=./h src d`, `git clone --confi=core.hooksPath=./h src d`,
		`git clone --co core.hooksPath=./h src d`, `git clone --con core.hooksPath=./h src d`, `git clone -qccore.hooksPath=./h src d`, `git clone -nqc core.hooksPath=./h src d`,
		`git clone -q -ccore.hooksPath=./h src d`, `git clone -vqc "$kv" src d`, `git clone -qc core.sshCommand=x src d`, `git clone -bmain -c core.hooksPath=./h src d`,
		// git takes a ONE-letter prefix of a long option when it is the only one (`ls-remote --u=` ran the command, `init --t=` copies the template's hooks); one that fits two is refused by git.
		`git ls-remote --u='rm -rf y' ../src`, `git ls-remote --e=x origin`, `git init --t=./t d`, `git clone --t=./t src d`, `git clone --u=x src d`, `git push --r=x origin`, `git archive --r=h HEAD`,
		`git config --e`, `git config --global --e`, `git rebase --e=x HEAD~1`, `git grep --o=x y`, `git fetch --u=x origin`, `git pull --u=x`,
		// `git send-email`, `git daemon` and `git instaweb` start the programs their options name, in spellings that keep turning up (send-email's Getopt::Long takes `-to-cmd=` after ONE dash,
		// `--smtp-server ~/x` is an absolute path once the shell has expanded it, instaweb's `-d` is `--httpd`; `-to-cmd` ran in real git), and an agent has no ordinary need for any of them: every use is held.
		`git send-email p.patch`, `git send-email --to=a@b.c p`, `git send-email --cc=a@b.c p`, `git send-email --to a@b.c p`, `git send-email --bcc=a@b p`, `git send-email --smtp-server=smtp.example.com p`,
		`git send-email --smtp-server smtp.example.com p`, `git send-email --smtp-server-port=587 p`, `git send-email --from=a@b --confirm=never --no-validate p`, `git send-email --sendmail-cmd=x p`,
		`git send-email --to-cmd=x p`, `git send-email --cc-cmd=x p`, `git send-email --header-cmd=x p`, `git send-email --smtp-server=/usr/sbin/sendmail p`, `git send-email --smtp-server="$s" p`,
		`git send-email -to-cmd='rm -rf y' p.patch`, `git send-email -sendmail-cmd='rm -rf y' p.patch`, `git send-email -cc-cmd 'rm -rf y' p.patch`, `git send-email -smtp-server=/tmp/x p.patch`,
		`git send-email --smtp-server ~/x p.patch`, `git send-email --smtp-server=~/x p.patch`, `git send-email -to-c=x p`,
		`git daemon`, `git daemon --verbose`, `git daemon --base-path=/srv --export-all`, `git daemon --access-hook=x`, `git daemon --access=x`,
		`git instaweb`, `git instaweb --start`, `git instaweb --stop`, `git instaweb --port=1234`, `git instaweb --httpd=x`, `git instaweb --httpd x`, `git instaweb -d 'rm -rf y'`, `git instaweb -dx`,
		// Found the same way as every other subcommand: behind its global options, a wrapper, a path, a hyphenated name, in a find and a shell.
		`git -C "$d" send-email p`, `git --no-pager send-email p`, `git -c user.name=a send-email p`, `sudo git send-email p`, `env FOO=1 git send-email p`, `xargs -n1 git send-email`,
		`chroot / git send-email p`, `nice git daemon`, `timeout 5 git instaweb`, `GIT send-email p`, `/usr/bin/git send-email p`, `'git' send-email p`, `git-send-email p`, `/usr/lib/git-core/git-send-email p`,
		`git-daemon`, `git-instaweb -d x`, `command git send-email p`, `bash -c "git send-email p"`, `FOO=1 git send-email p`, `xargs git-send-email`,
		// `git config` opens the editor for `-e` anywhere in a cluster of short options (real git: `-ef FILE` and `-et bool` ran it), and a first operand the shell computes may be `-e` or `edit`.
		`git config -ef FILE`, `git config -et bool`, `git config -ze`, `git config -le`, `git config --global -ef FILE`, `git config "$e"`, `git config --get "$k"`, `git config "$k"`, `git config --global "$k"`,
		// A clone's `--config` with a separate value and its `-c` in a cluster (four spellings that ran ./h/post-checkout).
		`git clone --conf core.hooksPath=./h src d`, `git clone --confi core.hooksPath=./h src d`, `git clone -qc core.hooksPath=./h src d`, `git clone --u 'rm -rf y' src d`, `git init --t ./t d`,
		// A word that starts with a literal dash and computes the rest is an option word whose letters nobody can read (real git: `x=e; git config "-$x"` and `e=edit; git config "--$e"` opened the editor).
		`git config "-$x"`, `git config -$x`, `git config "--$e"`, `git config --$e=x`, `git config --global "-$x"`, `git config "-${x}f" FILE`, "git config \"--`echo edit`\"",
		`git clone "-$x" core.hooksPath=./h src d`, `git clone "--$o" x src d`, `git clone --$o=x src d`, `git fetch "--$o" x origin`, `git pull "-$x" origin`, `git rebase "-$x" y`, `git grep "-$x" y`,
		`git push "--$o" x origin`, `git -"$x" status`, `git --"$o" status`, `git "-$x" 'alias.q=!rm -rf y' q`, `git -C . "--$o" status`,
		// The computed letter may come after a literal one (real git: each ran its command), the shell making `-qc`, `-nu` and `-ze` of them.
		`x=c; git clone "-q$x" core.hooksPath=./h src d`, `x=c; git clone -q"$x" core.hooksPath=./h src d`, `x=u; git clone "-n$x" 'rm -rf y' src d`, `x=e; git config "-z$x"`, `x=e; git config -z"$x"`,
		`git clone "-q${x}f" src d`, `git config -zl"$x"`, `git fetch "-q$x" origin`, `git rebase "-i$x" y`, `git -q"$x" status`, `git grep -n"$x" y`,
		// git's own global -C and -c take a separate word only (handle_options compares the whole word), so a glued computed value is no line git runs and is held; a subcommand's own -C"$n" passes (below).
		`git -C"$dir" status`, `git -c"$kv" status`, `git -C$x q`, `git -c$kv q`, "git -C`pwd` q",
		// Behind whatever runs it.
		`sudo git -c alias.x='!rm -rf y' x`, `env FOO=1 git -c alias.x='!rm -rf y' x`, `nice git -c alias.x='!rm -rf y' x`, `xargs -n1 git -c alias.x='!rm -rf y' x`,
		`chroot / git -c alias.x='!rm -rf y' x`, `GIT -c alias.x='!rm -rf y' x`, `/usr/bin/git -c alias.x='!rm -rf y' x`, `'git' -c alias.x='!rm -rf y' x`,
		`timeout 5 git -c alias.x='!rm -rf y' x`, `FOO=1 git -c alias.x='!rm -rf y' x`,
		`echo y | git -c credential.helper='!touch MK; true' credential fill`, `command git -c alias.x='!rm -rf y' x`, `exec git -c alias.x='!rm -rf y' x`, `bash -c "git -c alias.x='!rm -rf y' x"`,
		// `git config` writes the same keys to the file the next git reads.
		`git config alias.x '!rm -rf y'`, `git config --global alias.x '!rm -rf y'`, `git config --local core.sshCommand 'sh -c reboot'`, `git config set alias.x '!rm -rf y'`,
		`git config core.fsmonitor 'touch MK; true'`, `git config --file cfg alias.x '!rm -rf y'`, `git config -f cfg alias.y '!rm -rf y'`, `git config --add alias.x '!rm -rf y'`,
		`git config --replace-all core.editor x`, `git config "$k" "$v"`, `git config --global "$k" x`, `git config pull.rebase false`,
		`git config -e`, `git config --edit`, `git config edit`, `git config --global -e`, `git config --global edit`,
		`git -C "$d" config alias.x '!rm -rf y'`, `git --no-pager config alias.x '!rm -rf y'`, `git config alias.x '!rm -rf y' && git x`, `git config -t bool alias.x '!rm -rf y'`,
	} {
		if !IsIrreversible(line, nil) {
			t.Errorf("a git configuration that can run a command was not held on the attention rail: %s", line)
		}
		if !Classify(line, "/work").Uncertain {
			t.Errorf("a git configuration that can run a command was not held on the write arm: %s", line)
		}
	}
	// What a `find` runs is read by the attention rail only, as every other command a find runs is.
	for _, line := range []string{`find . -exec git -c alias.x='!rm -rf y' x \;`, `find . -execdir env git -c alias.x='!rm -rf y' x \;`, `find . -exec git config alias.x '!rm -rf y' \;`, `find . -exec git send-email {} \;`, `find . -exec git-send-email {} \;`} {
		if !IsIrreversible(line, nil) {
			t.Errorf("a git configuration that can run a command was not held behind a find: %s", line)
		}
	}
}

// What git is told that cannot run anything, and what only looks like a configuration, passes: the allowlisted keys with any value, a `-c` that is a subcommand's own, a global
// option's value, a read of the configuration, and a word `git` that is not the command.
func TestAGitCommandThatConfiguresNothingItRunsIsNotHeld(t *testing.T) {
	for _, line := range []string{
		`git -c user.name=a -c user.email=b@c commit -m z`, `git -c user.name="$n" -c user.email="$e" commit -m z`, `git -c USER.NAME=a commit`, `git -c user.signingkey=ABC commit -S`,
		`git -c color.ui=always diff`, `git -c color.diff.old='red bold' diff`, `git -c advice.detachedHead=false checkout HEAD`,
		`git -c init.defaultBranch=main init`, `git -c core.quotepath=off log`, `git -c core.autocrlf=false add f`, `git -c protocol.version=2 fetch`, `git --config-env=user.name=NAME commit`,
		`git -C"" status`, `git -C "" status`, `git -C '' log`, `git -C"" -c alias.q='!rm -rf y' q`, `git -C "$d" status`, `git -C "$d" -c user.name=a log`, `git --git-dir="$d/.git" log`, `git --git-dir "$d/.git" --work-tree "$d" status`, `git --work-tree "$w" --git-dir "$g" log`,
		`git --namespace "$n" log`, `git --no-pager log`, `git -p log`, `git --exec-path`, `git --version`, `git --help`, `git -c user.name=a`, `git`, `git -C "$d"`,
		`git commit -c HEAD`, `git log -c`, `git diff -c`, `git switch -c topic`, `git checkout -b topic`, `git show -c HEAD`, `git commit --allow-empty -c HEAD -m z`, `git branch -c old new`,
		`git log --config-env`, `git status -c alias.x=y`, `git log -c "$x"`, `git commit -c "$rev" -m z`,
		`git config user.name`, `git config --get core.pager`, `git config --list`, `git config --global --list`, `git config -l`, `git config --get-regexp alias`, `git config --unset alias.x`,
		`git config user.name x`, `git config --global user.email a@b`, `git config --global color.ui auto`, `git config core.autocrlf false`, `git config --global init.defaultBranch main`,
		`git config set user.name x`, `git config get core.pager`, `git config --global --unset-all alias.x`,
		`git clone src d`, `git clone -b main src d`, `git clone -bmain src d`, `git clone --depth 1 src d`, `git clone -o up src d`, `git clone -c user.name=a src d`, `git clone --config=user.name=a src d`,
		`git clone --config user.email=a@b src d`, `git clone -q -n src d`, `git clone --no-upload-pack src d`, `git clone --recurse-submodules src d`, `git clone -c user.name="$n" src d`,
		`git fetch -u origin`, `git fetch --update-head-ok`, `git fetch origin main`, `git fetch --all`, `git pull --rebase`, `git pull --ff-only`, `git ls-remote origin`, `git push origin main`,
		`git push --force origin x`, `git push -u origin main`, `git archive -o x.tar HEAD`, `git archive --format=tar HEAD`, `git rebase -i HEAD~1`, `git rebase -Xours main`, `git rebase -X theirs main`,
		`git rebase --onto a b`, `git rebase --continue`, `git rebase --abort`, `git bisect start`, `git bisect good`, `git bisect log`, `git submodule update --init`, `git submodule status`,
		`git submodule add url p`, `git submodule sync`, `git difftool -t vimdiff`, `git difftool --no-prompt`, `git difftool -y`, `git mergetool`, `git mergetool -t x`, `git filter-branch --prune-empty HEAD`,
		`git filter-branch -f HEAD`, `git grep -n foo`, `git grep -e x`, `git grep -i pattern`, `git grep -c x`, `git grep -C 2 x`, `git grep -- -O`, `git init`, `git init --bare`, `git init -b main`,
		`git log --exec=x`, `git status --upload-pack`, `git commit -x`, `git cherry-pick -x abc`, `git log -x`,
		`git config --fil cfg user.name x`, `git config --file=cfg user.name x`, `git config --type bool user.name x`, `git config --type=bool user.name true`, `git config --bl b user.name x`, `git config --li`,
		`git fetch --update-shallow origin`, `git fetch --update-head-ok origin`, `git push --recurse-submodules=check origin`, `git grep --only-matching x`, `git rebase --empty=drop main`,
		`git config --global --get-regexp alias`, `git config --default x --get user.name`,
		`git clone --depth=1 src d`, `git clone --branch=x src d`, `git clone -qb main src d`, `git clone --reference x src d`, `git clone --config`, `git clone -qn src d`, `git clone -q`, `git clone -c`,
		`git ls-remote --heads origin`, `git ls-remote --tags origin`, `git ls-remote --refs --sort=refname origin`, `git init --bare`, `git init --quiet`, `git push --force-with-lease origin x`, `git archive --format=tar --prefix=x/ HEAD`,
		`git config -fe user.name x`, `git config -f cfg user.name x`, `git config -l`, `git config -lz`, `git config --get user.name`, `git config user.name "$n"`, `git config --global user.email "$e"`,
		`git config user.name "$n"`, `git config --global user.name "$n"`, `git config -f "$f" user.name x`, `git config --file "$f" --get user.name`, `git clone --depth="$n" src d`, `git clone --depth "$n" src d`,
		`git fetch --depth="$n" origin`, `git clone -b "$b" "$url" "$dir"`, `git clone "$url" "$dir"`, `git fetch "$remote" "$branch"`, `git grep -C "$n" x`, `git grep -C"$n" x`, `git grep -e "$p"`,
		`git rebase -X"$s" main`, `git rebase -i "$base"`, `git log -"$n"`, `git push "$remote" "$branch"`, `git push --force-with-lease="$ref" origin x`, `git --git-dir="$g" log`, `git -C "$d" status`,
		`git log "-$n"`, `git log -"$n"`, `git diff "-$opt"`, `git checkout "-$b"`, `git commit -m "-$msg"`, `git config -f"$f" user.name x`, `git clone -b"$b" src d`, `git clone -o"$r" src d`,
		`echo git -c alias.x=y x`, `grep git -c file`, `ls git -c alias.x=y`, `git status; echo -c alias.x=y`, `echo "git config alias.x '!rm -rf y'"`, `git-lfs -c alias.x=y x`,
	} {
		if IsIrreversible(line, nil) {
			t.Errorf("paused a git command that configures nothing it runs: %s", line)
		}
		if Classify(line, "/work").Uncertain {
			t.Errorf("held a git command that configures nothing it runs: %s", line)
		}
	}
}

// The environment spellings of the same keys: the programs git starts. Each ran its marker in real bash (a pager or an editor in a pty). A program that does nothing, as the whole value, is the way a
// script keeps git from waiting for a terminal and is not held; the configuration injected by the GIT_CONFIG variables is held by prefix whatever it names.
func TestAnEnvironmentVariableThatNamesACommandGitRunsIsHeld(t *testing.T) {
	for _, line := range []string{
		`GIT_PAGER='touch MK; cat' git log`, `GIT_PAGER="sh -c reboot" git log`, `PAGER='sh -c reboot' git log`, `GIT_EXTERNAL_DIFF='touch MK; true' git diff`, `GIT_EDITOR='touch MK; true' git commit`,
		`EDITOR='touch MK; true' git commit`, `VISUAL='touch MK; true' git commit`, `GIT_SEQUENCE_EDITOR=x git rebase -i HEAD~1`, `GIT_ASKPASS=x git fetch`, `SSH_ASKPASS=x git fetch`,
		`GIT_SSH=x git fetch`, `GIT_PROXY_COMMAND=x git fetch`, `GIT_SSH_COMMAND='touch MK #' git fetch`, `LESSOPEN='|rm -rf y %s' less f`, `LESSCLOSE='rm -rf y %s %s' less f`, `LESSOPEN=x less f`, `export LESSOPEN='|x %s'`, `GIT_TEMPLATE_DIR=./t git clone src d`,
		`export GIT_PAGER='sh -c x'`, `export GIT_EXTERNAL_DIFF='touch MK; true'; git diff`, `env GIT_PAGER='x y' git log`, `sudo GIT_PAGER='x y' git log`, `declare -x GIT_PAGER='x y'`,
		`readonly GIT_EDITOR=x`, `GIT_PAGER="$p" git log`, `GIT_PAGER=$p git log`, `read GIT_PAGER`, `printf -v GIT_EDITOR x`, `GIT_PAGER='cat; x' git log`, `GIT_PAGER='cat -v' git log`,
		`GIT_PAGER=./cat git log`, `GIT_EDITOR=vim\ -c git`, `FOO=1 GIT_PAGER=x git log`, `GIT_PAGER=x GIT_EDITOR=true git log`, `GIT_PAGER+=x git log`,
		// Held by prefix before: the config git is handed through the environment.
		`GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=alias.x GIT_CONFIG_VALUE_0='!touch MK' git x`, `GIT_CONFIG_PARAMETERS="'alias.x'='!touch MK'" git x`, `GIT_CONFIG_GLOBAL=./cfg git status`,
		`GIT_EXEC_PATH=$PWD/b git xyz`,
	} {
		if !IsIrreversible(line, nil) {
			t.Errorf("an environment variable that names a command git runs was not held: %s", line)
		}
	}
	for _, line := range []string{
		`GIT_PAGER=cat git log`, `PAGER=cat git log`, `GIT_PAGER= git log`, `GIT_PAGER='' git log`, `GIT_PAGER="cat" git log`, `GIT_EDITOR=true git commit`, `GIT_EDITOR=: git commit`, `GIT_EDITOR=false git commit`,
		`EDITOR=vim git commit`, `VISUAL=nano git commit`, `PAGER=less git log`, `PAGER=more git log`, `export PAGER=cat`, `export EDITOR=nano`, `export GIT_PAGER=cat GIT_EDITOR=true`,
		`GIT_ASKPASS=echo git fetch`, `GIT_TERMINAL_PROMPT=0 git fetch`, `FOO=1 git log`, `GIT_AUTHOR_NAME=x git commit`, `GIT_DIR=. git status`, `LESS=-R less f`, `unset LESSOPEN`, `less f`, `GIT_TEMPLATE_DIR= git init`, `GIT_TEMPLATE_DIR='' git clone src d`, `LESSOPEN= less f`, `env GIT_PAGER=cat git log`, `env -u GIT_PAGER git log`,
		`unset GIT_PAGER`, `echo $GIT_PAGER`, `echo "$PAGER"`, `git log | cat`,
	} {
		if IsIrreversible(line, nil) {
			t.Errorf("paused an environment variable that names no command git runs: %s", line)
		}
	}
}
