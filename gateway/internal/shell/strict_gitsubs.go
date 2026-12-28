package shell

import "strings"

// gitDataRows are the git subcommands with no option that runs a command, one line each: the subcommand and a typical use with a computed word in it, which the row passes. Any word may
// follow them. A subcommand not here and not in gitOptionSubs pauses (`git difftool` among them: it starts a program by design, so it is the owner's to ask about, as `python` is).
const gitDataRows = `
status --short "$p"
log --oneline -n 5 "$rev"
diff --stat "$a..$b" -- src
show --stat "$rev"
add -A -- "$p"
commit -m "$msg"
checkout -b "$b"
switch "$b"
restore --staged "$f"
reset --soft "$rev"
merge --no-ff "$b"
branch -a --list "$pat"
stash push -m "$msg"
tag -l "$pat"
rev-parse --abbrev-ref HEAD
rev-list --count "$a..$b"
describe --tags "$rev"
blame -L 1,20 "$f"
shortlog -sn "$rev"
ls-files -m "$p"
ls-tree -r "$rev"
cat-file -p "$rev"
cherry-pick "$rev"
revert --no-edit "$rev"
mv "$a" "$b"
rm --cached "$f"
remote -v
apply --check "$f"
am --abort
format-patch -1 "$rev"
clean -n
gc --auto
fsck --no-dangling
count-objects -v
reflog -n 5
notes list
worktree list
show-ref --heads
show-branch "$a" "$b"
name-rev "$rev"
merge-base "$a" "$b"
diff-tree --no-commit-id -r "$rev"
diff-files --name-only
diff-index --cached HEAD
for-each-ref --format='%(refname)' "$pat"
symbolic-ref HEAD
update-ref -d "$ref"
update-index --refresh
write-tree
read-tree "$rev"
commit-tree "$tree" -m "$msg"
hash-object -w "$f"
var GIT_AUTHOR_IDENT
version --build-options
bundle verify "$f"
cherry -v "$a" "$b"
check-ignore -v "$f"
check-attr -a "$f"
sparse-checkout list
stage "$f"
whatchanged -n 3
range-diff "$a" "$b" "$c"
interpret-trailers --parse "$f"
rerere status
pack-refs --all
prune --dry-run
repack -ad
merge-tree "$a" "$b"
patch-id --stable
unpack-file "$rev"
mktree --batch
mktag
verify-commit "$rev"
verify-tag "$tag"
`

// gitOptionSubs own an option that runs a command (their exec options come from gitCommandOptions) or take a config key or a command as an operand.
var gitOptionSubs = map[string]*strictRow{
	"clone": {kind: kOptions, set: spec(`-q -v -n -l -s -o= -b= -j= -c= --quiet --verbose --progress --no-checkout --bare --mirror --no-tags --single-branch --no-single-branch
		--recursive --recurse-submodules --shallow-submodules --no-shallow-submodules --remote-submodules --sparse --also-filter-submodules --local --no-local --no-hardlinks --shared --dissociate
		--depth= --shallow-since= --shallow-exclude= --branch= --origin= --reference= --reference-if-able= --separate-git-dir= --jobs= --filter= --bundle-uri= --ref-format=
		--reject-shallow --no-reject-shallow --config= !-u= !--upload-pack= !--template= --`),
		pass:  []string{"git clone https://x/y.git d", "git clone --depth 1 -b main -- \"$url\" \"$dir\"", "git clone \"https://github.com/$o/$r.git\" \"./$r\"", "git clone -c user.name=x src d"},
		pause: []string{"git clone \"$url\" \"$dir\"", "git clone -c core.hooksPath=./h src d", "git clone --upload-pack=x src d", "git clone --template=./t src d", "c=-c; git clone \"$c\" core.hooksPath=./h src d"}},
	"fetch": {kind: kOptions, set: spec(`-q -v -a -p -t -f -n -j= -4 -6 -u --all --append --atomic --depth= --deepen= --shallow-since= --shallow-exclude= --unshallow --update-shallow --dry-run
		--force --keep --multiple --prune --prune-tags --tags --no-tags --jobs= --set-upstream --recurse-submodules --no-recurse-submodules --quiet --verbose --progress --filter=
		--negotiate-only --porcelain --write-fetch-head --no-write-fetch-head --refetch --auto-gc --no-auto-gc --update-head-ok --ipv4 --ipv6 --prefetch --show-forced-updates
		--no-show-forced-updates !--upload-pack= --`),
		pass:  []string{"git fetch origin", "git fetch --prune origin main", "git fetch origin \"refs/heads/$b\""},
		pause: []string{"git fetch --upload-pack=x origin", "git fetch --upl=x origin", "git fetch \"$r\" main", "git fetch origin \"$b\""}},
	"pull": {kind: kOptions, set: spec(`-q -v -a -p -t -f -n -j= -4 -6 -r -s= -X= --all --append --depth= --deepen= --unshallow --dry-run --force --keep --prune --tags --no-tags --jobs=
		--quiet --verbose --progress --rebase --no-rebase --ff --no-ff --ff-only --squash --no-squash --commit --no-commit --edit --no-edit --autostash --no-autostash --strategy=
		--strategy-option= --verify-signatures --no-verify-signatures --stat --no-stat --log --no-log --signoff --no-signoff --recurse-submodules --no-recurse-submodules --set-upstream
		--update-head-ok !--upload-pack= --`),
		pass:  []string{"git pull", "git pull --rebase origin main", "git pull origin \"refs/heads/$b\"", "b=main; git pull origin \"$b\"", "git pull origin -- \"$b\""},
		pause: []string{"git pull origin \"$b\"", "b=$(cat f); git pull origin \"$b\"", "read b; git pull origin \"$b\"", "git pull --upload-pack=x origin"}},
	"push": {kind: kOptions, set: spec(`-q -v -f -u -n -d -o= --all --branches --mirror --prune --tags --follow-tags --dry-run --delete --force --force-with-lease --force-if-includes
		--set-upstream --no-verify --verify --atomic --porcelain --quiet --verbose --progress --thin --no-thin --signed --no-signed --push-option= --recurse-submodules --repo=
		--no-force-with-lease --ipv4 --ipv6 !--receive-pack= !--exec= --`),
		pass:  []string{"git push origin main", "git push -u origin \"refs/heads/$b\""},
		pause: []string{"git push --receive-pack=x origin", "git push origin \"$b\""}},
	"ls-remote": {kind: kOptions, set: spec(`-q -h -t --quiet --heads --tags --refs --get-url --sort= --symref -o= --server-option= !--upload-pack= !--exec= --`),
		pass: []string{"git ls-remote origin", "git ls-remote --heads origin main"}, pause: []string{"git ls-remote --upload-pack=x origin", "git ls-remote \"$u\""}},
	"rebase": {kind: kOptions, set: spec(`-i -q -v -f -m -s= -X= -r -n -C= --continue --abort --skip --quit --edit-todo --show-current-patch --onto= --root --autosquash --no-autosquash
		--autostash --no-autostash --keep-base --interactive --quiet --verbose --force-rebase --no-ff --merge --strategy= --strategy-option= --rebase-merges --no-rebase-merges
		--update-refs --no-update-refs --fork-point --no-fork-point --signoff --stat --no-stat --reapply-cherry-picks --empty= --committer-date-is-author-date --ignore-date
		--reset-author-date !-x= !--exec= --`),
		pass: []string{"git rebase origin/main", "git rebase --onto main a b"}, pause: []string{"git rebase -x 'make' main", "git rebase --exec=make main", "git rebase \"$b\""}},
	"grep": {kind: kOptions, set: spec(`-i -v -w -x -E -F -P -G -a -I -n -l -L -c -o -q -h -H -z -r -p -W -3 -e= -f= -A= -B= -C= -m= --no-index --untracked --cached --no-exclude-standard --exclude-standard
		--recurse-submodules --text --ignore-case --invert-match --word-regexp --extended-regexp --fixed-strings --perl-regexp --basic-regexp --line-number --column --count
		--files-with-matches --files-without-match --only-matching --quiet --heading --break --full-name --max-depth= --max-count= --threads= --show-function --function-context
		--and --or --not --all-match --null --no-recursive --recursive --after-context= --before-context= --context= --name-only --no-color --color= --no-line-number !-O? !--open-files-in-pager? --`),
		pass: []string{"git grep -n foo", "git grep -e \"$pat\" -- src"}, pause: []string{"git grep -O 'sh' foo", "git grep --open-files-in-pager=sh foo", "git grep \"$pat\""}},
	"archive": {kind: kOptions, set: spec(`-o= -l -v -0 -1 -2 -3 -4 -5 -6 -7 -8 -9 --format= --prefix= --output= --list --worktree-attributes --verbose !--exec= !--remote= --`),
		pass: []string{"git archive --format=tar HEAD"}, pause: []string{"git archive --remote=x HEAD", "git archive --exec=sh --remote=x HEAD"}},
	"init": {kind: kOptions, set: spec(`-q -b= --quiet --bare --initial-branch= --separate-git-dir= --shared? --object-format= --ref-format= !--template= --`),
		pass: []string{"git init", "git init -b main d"}, pause: []string{"git init --template=./t d"}},
	"config": {kind: kOptions, set: spec(`--global --local --system --worktree --file= -f= --list -l --get --get-all --get-regexp --unset --unset-all --add --replace-all --bool --int --path --null -z
		--show-origin --show-scope --name-only --type= --default= --includes --no-includes --`),
		pass: []string{"git config --get user.name", "git config --list", "git config user.name x"}, pause: []string{"git config alias.x '!rm -rf y'", "git config core.sshCommand x", "git config -e", "git config \"$k\" v"}},
	"submodule": {kind: kOptions, set: spec(`-q -f -N -n= -j= -b= --quiet --init --recursive --remote --force --no-fetch --checkout --merge --rebase --depth= --jobs= --reference= --name=
		--branch= --cached --files --summary-limit= --all --no-recurse-submodules --dissociate --single-branch --no-single-branch --`),
		pass: []string{"git submodule update --init --recursive", "git submodule status"}, pause: []string{"git submodule foreach 'rm x'"}},
	"bisect": {kind: kOptions, set: spec(`--no-checkout --first-parent --term-new= --term-old= --term-good= --term-bad= --`),
		pass: []string{"git bisect start", "git bisect good"}, pause: []string{"git bisect run ./t.sh"}},
}

var gitSubs = buildGitSubs()

func buildGitSubs() map[string]*strictRow {
	t := map[string]*strictRow{}
	for _, example := range strings.Split(strings.TrimSpace(gitDataRows), "\n") {
		t[strings.Fields(example)[0]] = &strictRow{kind: kData, pass: []string{"git " + example}}
	}
	for n, row := range gitOptionSubs {
		t[n] = row
	}
	return t
}
