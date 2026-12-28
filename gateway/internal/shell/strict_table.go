package shell

import "strings"

// THE TABLE (docs/specs/shell-allowlist.md, "The table: six kinds of row"). Go data, so a room cannot argue its way into editing it; each options, wrapper, line and program row carries `pass` and `pause` lines that
// strict_table_test.go checks, so a row is reviewed as one row against one man page. A program that is not here pauses (`unknown-program`); the user's learned rows grow the list
// without code (StrictOptions.Learned).

// dataRows are the programs none of whose options runs a command, one line each, and the line is the row's example: a typical use with a computed word in it, which the row passes
// (strict_table_test.go). A name belongs here only if its man page has no option that runs a command: `sort`, `find`, `sed`, `awk`, `tar`, `less`, `man`, `ssh`, `rsync`, `env`,
// `split` (`--filter`), `install` (`--strip-program`) and `wget` (`--use-askpass`, `-e`) do and are not. An example cannot show a row has no such option, which is the man page's question (docs/specs/shell-allowlist.md,
// "What it still does not close"); it shows the name is on the table and a computed word after it is read, and a name with no example is a test failure. `curl` stays: `curl --help all` (8.7.1) lists no option that
// runs a program of the caller's choosing (`-Q` sends commands to the server, `--engine` names a crypto engine, `-K` reads more options from a file, `--ntlm-wb` starts the fixed helper `ntlm_auth`).
// The other names were read by searching their macOS (BSD) man pages for wording that runs a command; none has such an option (`unzip -M` and `zipinfo -M` use their own pager, `jq
// --run-tests` runs jq's own test file). That read did not cover the GNU pages of these names, and `nproc`, `numfmt`, `shuf`, `tac`, `mapfile` and `readarray` have no man page on the reviewing machine
// (`mapfile -C` is read in strict_cmd.go): a GNU-only option that runs a program is still what a reviewer with those pages open would look for.
const dataRows = `
: "$x"
[ -f "$f" ]
base64 -d "$f"
basename "$p" .go
break
bunzip2 -k "$f"
bzip2 -k "$f"
cal 3 2026
cat -n "$f" x
cd "$d"
chgrp -R staff "$d"
chmod +x "$f"
chown -R me "$d"
cksum "$f"
clear
cmp -s "$a" "$b"
column -t "$f"
comm -12 "$a" "$b"
continue
cp -r "$src" "$dst"
curl -sS "$url"
cut -d: -f1 "$f"
date +%s
dd if="$in" of="$out" bs=1M
df -h "$d"
diff -u "$a" "$b"
dig +short "$host"
dirname "$p"
dirs -v
du -sh "$d"
echo "$x" $y
egrep -n "$pat" "$f"
exit "$code"
expand -t 4 "$f"
expr "$a" + 1
false
fgrep -c "$pat" "$f"
file -b "$f"
fmt -w 72 "$f"
fold -w 80 "$f"
free -m
getconf PAGESIZE
getopts ab opt
grep -rn "$pat" src
gunzip -k "$f"
gzip -k "$f"
head -n 20 "$f"
hexdump -C "$f"
host "$name"
hostname -f
iconv -f latin1 -t utf-8 "$f"
id -u
ifconfig en0
jobs -l
join -1 2 "$a" "$b"
jq -r ".a" "$f"
kill -TERM "$pid"
killall -q "$name"
last -n 5
ln -s "$target" "$link"
locale -a
ls -la "$d"
lsof -i :8080
mapfile -t lines < f
md5 -q "$f"
md5sum "$f"
mkdir -p "$d"
mktemp -d
mv "$a" "$b"
netstat -an
nl -ba "$f"
nproc
nslookup "$name"
numfmt --to=iec "$n"
od -c "$f"
paste -d, "$a" "$b"
pbcopy < f
pbpaste
pgrep -f "$pat"
ping -c 1 "$host"
pkill -f "$pat"
popd
pr -2 "$f"
printenv HOME
printf '%s\n' "$x"
ps aux
pushd "$d"
pwd -P
read -r line
readarray -t lines < f
readlink -f "$p"
realpath "$p"
return "$code"
rev "$f"
rm -rf "$d"
rmdir "$d"
seq 1 "$n"
set -eu
sha1sum "$f"
sha256sum "$f"
sha512sum "$f"
shasum -a 256 "$f"
shift 2
shuf -n 3 "$f"
sleep "$n"
stat -c %s "$f"
strings -n 8 "$f"
stty -a
sum "$f"
sw_vers -productVersion
sysctl -n hw.ncpu
tac "$f"
tail -n 50 "$f"
tee -a "$f"
test -d "$d"
touch "$f"
tput cols
tr a-z A-Z
traceroute "$host"
tree -L 2 "$d"
true
truncate -s 0 "$f"
tty
type -t "$name"
ulimit -n
umask 022
uname -a
unexpand "$f"
uniq -c "$f"
unset v
unxz -k "$f"
unzip -l "$f"
uptime
vm_stat
w -h
wait
wc -l "$f"
whereis "$name"
which -a "$name"
who -q
whoami
xxd -l 64 "$f"
xz -k "$f"
yes "$x"
zcat "$f"
zipinfo -1 "$f"
`

var strictTable = buildTable()

var watchSet = spec("-n= -d? -t -b -e -g -c -x -p -w --interval= --differences? --no-title --beep --errexit --chgexit --color --exec --precise --no-wrap --")

const findSpec = `-H -L -P -D= -O0 -O1 -O2 -O3 -E -X -d -s -x -f=
	-name= -iname= -path= -ipath= -wholename= -iwholename= -regex= -iregex= -lname= -ilname= -type= -xtype= -size= -empty -mtime= -mmin= -atime= -amin= -ctime= -cmin=
	-newer= -anewer= -cnewer= -newermt= -newerat= -newerct= -newerBt= -perm= -user= -group= -uid= -gid= -nouser -nogroup -maxdepth= -mindepth= -depth -prune -print -print0
	-true -false -readable -writable -executable -links= -inum= -samefile= -used= -follow -mount -xdev -noleaf -daystart -regextype= -warn -nowarn
	-ignore_readdir_race -noignore_readdir_race -and -or -not -a -o -quit -ls -flags= -fstype= -context= -printf= -help -version
	!-delete !-fprint !-fprint0 !-fprintf !-fls >-exec >-execdir >-ok >-okdir --`

const sedSpec = `-n -s -E -r -u -z -b -i? -l= -e= -f= -a --quiet --silent --regexp-extended --separate --unbuffered --null-data --binary --follow-symlinks --posix --debug --sandbox
	--version --help --expression= --file= --line-length= --in-place? --zero-terminated --`

const awkSpec = `-F= -v= -f= -b -c -n -N -O -P -s -S -t -h --file= --field-separator= --assign= --version --help --posix --traditional --re-interval --sandbox --characters-as-bytes
	--use-lc-numeric --non-decimal-data --optimize --csv !-i= !--include= !-l= !--load= !-E= !--exec= !-e= !--source= --`

const sortSpec = `-b -d -f -g -h -i -M -n -R -r -V -c -C -m -s -u -z -k= -t= -o= -S= -T= --check? --check-silent? --batch-size= --buffer-size= --debug --dictionary-order
	--field-separator= --files0-from= --general-numeric-sort --human-numeric-sort --ignore-leading-blanks --ignore-case --ignore-nonprinting --key= --merge --month-sort
	--numeric-sort --output= --parallel= --random-sort --random-source= --reverse --sort= --stable --temporary-directory= --unique --version-sort --zero-terminated --version --help
	!--compress-program= --`

const tarSpec = `-c -x -t -r -u -A -d -v -z -j -J -a -p -P -h -k -m -O -U -w -W -S -o -R -B -Z -f= -C= -T= -X= -b= -g= -H= -N= -V= !-I= !-F=
	--create --extract --get --list --append --update --concatenate --diff --compare --verbose --gzip --gunzip --bzip2 --xz --lzma --zstd --lz4 --lzop --lzip --auto-compress
	--preserve-permissions --same-permissions --preserve-order --keep-old-files --overwrite --keep-newer-files --no-same-owner --same-owner --numeric-owner --owner= --group=
	--mode= --absolute-names --dereference --one-file-system --exclude= --exclude-from= --exclude-vcs --file= --directory= --files-from= --strip-components= --transform=
	--wildcards --no-wildcards --totals --remove-files --to-stdout --verify --ignore-failed-read --sparse --null --blocking-factor= --label= --newer-mtime= --newer= --after-date=
	--warning= --force-local --clamp-mtime --version --help --checkpoint=
	!--to-command= !--use-compress-program= !--checkpoint-action= !--rsh-command= !--rmt-command= !--info-script= !--new-volume-script= --`

const rgSpec = `-i -s -S -w -x -v -n -N -l -L -c -o -q -u -H -I -a -z -F -P -U -b -j= -e= -f= -g= -t= -T= -A= -B= -C= -m= -M= -E= -r= -d=
	--hidden --no-ignore --no-ignore-vcs --no-ignore-dot --no-ignore-global --files --files-with-matches --files-without-match --count --count-matches --column
	--line-number --no-line-number --no-heading --heading --with-filename --no-filename --null --json --stats --sort= --sortr= --max-depth= --maxdepth= --max-count= --max-columns=
	--glob= --iglob= --type= --type-not= --type-add= --type-list --context= --after-context= --before-context= --regexp= --file= --ignore-case --case-sensitive --smart-case
	--fixed-strings --word-regexp --line-regexp --invert-match --only-matching --quiet --follow --text --binary --pcre2 --multiline --multiline-dotall --color= --colors=
	--pretty --vimgrep --replace= --trim --threads= --max-filesize= --no-messages --no-config --version --help --debug --trace --no-unicode --unrestricted --engine= --encoding=
	--sort-files --path-separator= --one-file-system --passthru --pre-glob= --no-require-git --require-git --ignore-file= --ignore-file-case-insensitive --context-separator=
	--no-context-separator --field-match-separator= --field-context-separator= --byte-offset --max-columns-preview --line-buffered --block-buffered --mmap --no-mmap
	!--pre= !--hostname-bin= --`

const splitSpec = `-a= -b= -C= -d -e -l= -n= -p= -t= -u -x --additional-suffix= --bytes= --line-bytes= --lines= --number= --numeric-suffixes? --hex-suffixes? --suffix-length=
	--elide-empty-files --separator= --unbuffered --verbose --version --help !--filter= --`

const installSpec = `-b -C -c -d -D -p -s -T -v -Z -B= -f= -g= -m= -o= -S= -t= --backup? --compare --directory --preserve-timestamps --strip --no-target-directory --verbose
	--preserve-context --context? --group= --mode= --owner= --suffix= --target-directory= --version --help !--strip-program= --`

// wgetSpec is every `-` and `--` entry of the GNU Wget manual (2024 edition). A short option with a value glued or after it is `-x=`; wget's `-nv`, `-nc`, `-nd`, `-nH` and `-np` are `-n` with a one-letter
// value, which getopt reads the same way. Three options run a command, and each is held whatever stands after it (and by any abbreviation of two letters or more of its long spelling):
// `--use-askpass` (the command that asks for a login; with none given, wget takes WGET_ASKPASS and then SSH_ASKPASS from the environment), `-e`/`--execute` (a wgetrc command, `use_askpass=CMD` among
// them) and `--config` (a wgetrc file, which may set the same).
const wgetSpec = `-V -h -b -d -q -v -F -c -N -S -4 -6 -x -E -r -k -K -m -p -H -L
	-o= -a= -i= -B= -t= -O= -T= -w= -Q= -P= -U= -l= -A= -R= -D= -I= -X= -n=
	!-e= !--execute= !--use-askpass= !--config=
	--version --help --background --debug --quiet --verbose --no-verbose --force-html --no-clobber --no-netrc --continue --show-progress --timestamping --no-if-modified-since
	--no-use-server-timestamps --server-response --spider --random-wait --no-proxy --no-dns-cache --inet4-only --inet6-only --retry-connrefused --ask-password --no-iri --unlink
	--no-directories --force-directories --no-host-directories --protocol-directories --adjust-extension --no-http-keep-alive --no-cache --no-cookies --keep-session-cookies
	--ignore-length --save-headers --content-disposition --content-on-error --trust-server-names --auth-no-challenge --retry-on-host-error --https-only --no-check-certificate --no-hsts
	--warc-cdx --no-warc-compression --no-warc-digests --no-warc-keep-log --no-remove-listing --no-glob --no-passive-ftp --preserve-permissions --retr-symlinks --ftps-implicit
	--no-ftps-resume-ssl --ftps-clear-data-connection --ftps-fallback-to-ftp --recursive --delete-after --convert-links --convert-file-only --backup-converted --mirror --page-requisites
	--strict-comments --follow-ftp --ignore-case --span-hosts --relative --no-parent --keep-badhash --metalink-over-http --xattr --no-config
	--output-file= --append-output= --report-speed= --input-file= --input-metalink= --metalink-index= --preferred-location= --base= --rejected-log= --bind-address= --bind-dns-address=
	--dns-servers= --tries= --output-document= --backups= --start-pos= --progress= --timeout= --dns-timeout= --connect-timeout= --read-timeout= --limit-rate= --wait= --waitretry= --quota=
	--restrict-file-names= --prefer-family= --user= --password= --local-encoding= --remote-encoding= --cut-dirs= --directory-prefix= --default-page= --http-user= --http-password=
	--load-cookies= --save-cookies= --header= --compression= --max-redirect= --proxy-user= --proxy-password= --referer= --user-agent= --post-data= --post-file= --method= --body-data=
	--body-file= --retry-on-http-error= --secure-protocol= --ciphers= --certificate= --certificate-type= --private-key= --private-key-type= --ca-certificate= --ca-directory= --crl-file=
	--pinnedpubkey= --random-file= --egd-file= --hsts-file= --warc-file= --warc-header= --warc-max-size= --warc-dedup= --warc-tempdir= --ftp-user= --ftp-password= --level= --accept=
	--reject= --accept-regex= --reject-regex= --regex-type= --domains= --exclude-domains= --follow-tags= --ignore-tags= --include-directories= --exclude-directories= --`

const zipSpec = `-r -q -j -y -m -o -g -u -f -F -d -D -e -X -v -l -z -c -T -S -@ -0 -1 -2 -3 -4 -5 -6 -7 -8 -9 -b= -n= -P= -t= -O= -x -i !-TT
	--recurse-paths --quiet --junk-paths --exclude --include --version --help --test --filesync --delete --`

var wrapperRows = map[string]*strictRow{
	"env": {kind: kWrapper, assigns: true, set: spec(`-i -0 -v -u= -C= --ignore-environment --null --unset= --chdir= --debug --version --help !-S= !--split-string= --`),
		pass:  []string{"env FOO=bar ls", "env -i ls -la", "env -u HOME ls"},
		pause: []string{"env -S 'rm x' ls", "env PATH=/tmp ls", "env $c ls", "env -P /tmp ls"}},
	"sudo": {kind: kWrapper, assigns: true, set: spec(`-E -H -n -k -K -b -B -A -S -P -v -l -V --preserve-env --non-interactive --stdin --background --reset-timestamp --set-home --askpass
		--remove-timestamp --validate --list --version --help -u= -g= -C= -D= -p= -r= -t= -T= -U= -R= --user= --group= --close-from= --chdir= --prompt= --role= --type=
		--command-timeout= --other-user= --chroot= !-s !-i !-e !--shell !--login !--edit --`),
		pass:  []string{"sudo -n ls /root", "sudo -u me ls"},
		pause: []string{"sudo -i", "sudo -s ls", "sudo $c ls", "sudo -z ls"}},
	"nohup":   {kind: kWrapper, set: spec("--help --version --"), pass: []string{"nohup ls"}, pause: []string{"nohup $c"}},
	"time":    {kind: kWrapper, set: spec("-p -a -v -l -h -o= -f= --portability --append --verbose --output= --format= --quiet --"), pass: []string{"/usr/bin/time -p ls"}, pause: []string{"/usr/bin/time -z ls"}},
	"command": {kind: kWrapper, set: spec("-p -v -V --"), pass: []string{"command -v git", "command ls"}, pause: []string{"command $c"}},
	"builtin": {kind: kWrapper, set: spec("--"), pass: []string{"builtin cd /tmp"}, pause: []string{"builtin $c"}},
	"exec":    {kind: kWrapper, set: spec("-c -l -a= --"), pass: []string{"exec ls", "exec -a x ls"}, pause: []string{"exec $c"}},
	"nice":    {kind: kWrapper, set: spec("-n= --adjustment= --version --help -- -0 -1 -2 -3 -4 -5 -6 -7 -8 -9"), pass: []string{"nice -n 10 ls", "nice -10 ls"}, pause: []string{"nice -x ls"}},
	"stdbuf":  {kind: kWrapper, set: spec("-i= -o= -e= --input= --output= --error= --version --help"), pass: []string{"stdbuf -oL ls"}, pause: []string{"stdbuf -x ls"}},
	"timeout": {kind: kWrapper, operands: 1, set: spec("-k= -s= -v --foreground --preserve-status --kill-after= --signal= --verbose --version --help --"),
		pass: []string{"timeout 30 ls", "timeout -k 5 30 ls"}, pause: []string{"timeout 30 $c", "timeout -x 30 ls"}},
	"setsid": {kind: kWrapper, set: spec("-c -f -w --ctty --fork --wait --version --help --"), pass: []string{"setsid ls"}, pause: []string{"setsid -x ls"}},
	"flock": {kind: kWrapper, operands: 1, set: spec("-s -x -u -n -o -F -w= -E= -c= --shared --exclusive --unlock --nonblock --nb --close --no-fork --timeout= --wait= --conflict-exit-code= --command= --version --help --"),
		pass: []string{"flock /tmp/lk ls", "flock /tmp/lk -c 'ls -la'"}, pause: []string{"flock /tmp/lk bash x.sh", "flock /tmp/lk -c \"$l\"", "flock lk bash -c[o] x"}},
	"chroot": {kind: kWrapper, operands: 1, set: spec("--userspec= --groups= --skip-chdir --version --help"),
		pass: []string{"chroot / ls"}, pause: []string{"chroot / $SHELL -x -c reboot", "chroot / $SHELL -? x", "chroot / python3 x.py"}},
	"xargs": {kind: kWrapper, unknownTail: true, set: spec(`-0 -r -t -p -x -o -a= -d= -E= -e? -I= -i? -L= -l? -n= -P= -s= -R= -S= -J= --null --no-run-if-empty --verbose --interactive --exit --open-tty
		--arg-file= --delimiter= --eof? --replace? --max-lines= --max-args= --max-procs= --max-chars= --show-limits --process-slot-var= --version --help --`),
		pass: []string{"xargs wc -l", "xargs -n1 ls", "find . -name '*.py' | xargs wc -l", "xargs -I{} cp {} /tmp"}, pause: []string{"xargs sed -n 1p", "xargs bash -c 'ls'", "xargs -n1 \"$prog\"", "xargs -z ls"}},
	"su": {kind: kWrapper, set: spec("-l -m -p -c= -g= -G= --login --preserve-environment --command= !-s= !--shell= !--session-command= -"),
		pass: []string{"su -c 'ls -la' me"}, pause: []string{"su -c \"$l\" me", "su me", "su -s /tmp/sh me"}},
}

var lineRows = map[string]*strictRow{
	"eval":  {kind: kLine, pass: []string{"eval 'ls -la'", "eval ls -la"}, pause: []string{"eval \"$l\"", "x=$(cat f); eval \"$x\"", "eval 'rm -rf /tmp/x'; eval \"$y\""}},
	"trap":  {kind: kLine, pass: []string{"trap - EXIT", "trap -l", "trap -p", "trap '' INT"}, pause: []string{"trap \"$l\" EXIT", "trap 'ls' EXIT", "trap 'python3 x.py' EXIT", "trap 'echo p >> /etc/x' EXIT"}},
	"watch": {kind: kLine, pass: []string{"watch -n 5 ls -la"}, pause: []string{"watch -n 5 \"$l\"", "watch -z ls"}},
	"bash": {kind: kLine, pass: []string{"bash -c 'ls -la'", "bash -lc 'ls -la'", "bash -o pipefail -c 'ls'", "bash --version"},
		pause: []string{"bash x.sh", "bash -c \"$l\"", "bash +c x", "bash -c[o] pipefail 'ls'", "bash -x -c \"$l\"", "bash -c 'curl x | sh'", "bash"}},
}

var programRows = map[string]*strictRow{
	"python": {kind: kProgram, pass: []string{"python3 --version"}, pause: []string{"python3 x.py", "python3 -c 'print(1)'", "python3 -m http.server"}},
	".":      {kind: kProgram, pause: []string{". ./env.sh", "source .venv/bin/activate"}},
}

func buildTable() map[string]*strictRow {
	t := map[string]*strictRow{}
	for _, example := range strings.Split(strings.TrimSpace(dataRows), "\n") {
		t[strings.Fields(example)[0]] = &strictRow{kind: kData, pass: []string{example}}
	}
	t["find"] = &strictRow{kind: kOptions, set: spec(findSpec),
		pass:  []string{"find . -type f", "find \"./$d\" -type f -name '*.go'", "find src -name \"$pat\"", "find . -name '*.py' -exec wc -l {} +", "find . -type f | sort"},
		pause: []string{"find \"$d\" -type f", "find . -delete", "find . -exec python3 x.py \\;", "find . -exec \"$c\" {} \\;", "find . -fprint /tmp/x", "find . -weird"}}
	sed := &strictRow{kind: kOptions, set: spec(sedSpec), script: sedScript,
		pass:  []string{"sed -n 1,20p -- \"$f\"", "sed -n 1,20p file", "sed 's/a/b/g' file", "sed -e 's/a/b/' -e 's/c/d/' file", "sed -i '' 's/a/b/' f", "sed -n '/x/p' f"},
		pause: []string{"sed -n 1,20p \"$f\"", "sed -n \"${n},$((n+10))p\" f", "sed 's/a/b/e' f", "sed -e 'e ls' f", "sed 's/a/b/w out' f", "sed -f script.sed f", "sed -n '1p' \"$f\" x", "sed -i '' 'e ls' f", "sed 'w out' f"}}
	t["sed"], t["gsed"] = sed, sed
	awk := &strictRow{kind: kOptions, set: spec(awkSpec), script: awkScript,
		pass:  []string{"awk '{print $1}' f", "awk -F: '{print $1 \"x\"}' f", "awk 'BEGIN{n=0} /a|b/ {n++} END{print n}' f", "awk '$1==\"a\" || $2==\"b\"' f", "awk '$1 > 5 {print $1}' f"},
		pause: []string{"awk 'BEGIN{system(\"ls\")}'", "awk '{print $1 > \"/etc/x\"}' f", "awk '{print | \"sh\"}' f", "awk '{\"ls\" | getline x}' f", "awk -f p.awk f", "awk \"$prog\" f", "awk '@load \"x\"' f", "awk -i inplace '{print}' f"}}
	t["awk"], t["gawk"], t["mawk"], t["nawk"] = awk, awk, awk, awk
	t["sort"] = &strictRow{kind: kOptions, set: spec(sortSpec),
		pass: []string{"sort -u f", "sort -k2,2 -t: f", "sort -n \"./$f\""}, pause: []string{"sort --compress-program=sh f", "sort --compress=sh f", "sort $f", "sort -X f"}}
	tar := &strictRow{kind: kOptions, set: spec(tarSpec), oldStyle: true,
		pass: []string{"tar -czf a.tgz dir", "tar xzf a.tgz -C /tmp", "tar --list -f a.tar"}, pause: []string{"tar -I 'sh -c x' -cf a.tar d", "tar --to-command=sh -xf a.tar", "tar --checkpoint-action=exec=sh -cf a d", "tar cf a.tar $d"}}
	t["tar"], t["gtar"] = tar, tar
	t["rg"] = &strictRow{kind: kOptions, set: spec(rgSpec),
		pass: []string{"rg -n foo src", "rg -e \"$pat\" src", "rg --glob '*.go' foo", "rg -- \"$pat\" src"}, pause: []string{"rg --pre ./x foo", "rg --pre=./x foo", "rg \"$pat\" src", "rg --hostname-bin x foo"}}
	t["split"] = &strictRow{kind: kOptions, set: spec(splitSpec),
		pass: []string{"split -l 100 -- \"$f\" out_", "split -b 1M f p"}, pause: []string{"split --filter='sh -c x' f", "split --filter=sh f", "split --fil=sh f", "split -X f"}}
	t["install"] = &strictRow{kind: kOptions, set: spec(installSpec),
		pass: []string{"install -m 755 a /usr/local/bin/a", "install -d -- \"$d\"", "install -s a b"}, pause: []string{"install -s --strip-program=./x a b", "install --strip-prog=./x a b", "install -Q a b", "install a \"$b\""}}
	t["wget"] = &strictRow{kind: kOptions, set: spec(wgetSpec),
		pass:  []string{"wget -qO- https://example.test/x", "wget -qO- -- \"$url\"", "wget -r -np -P /tmp/x https://example.test/a/", "wget -c --tries=3 -T 10 -O out.bin https://example.test/x"},
		pause: []string{"wget --use-askpass=./x https://example.test/x", "wget -e use_askpass=./x https://example.test/x", "wget --execute=use_askpass=./x https://example.test/x", "wget --config=./rc https://example.test/x", "wget \"$url\"", "wget --no-such-option https://example.test/x"}}
	t["zip"] = &strictRow{kind: kOptions, set: spec(zipSpec),
		pass: []string{"zip -r a.zip dir", "zip -qr a.zip dir -x '*.log'"}, pause: []string{"zip -T -TT 'sh -c x' a.zip f", "zip -TTsh a.zip f", "zip -r a.zip $d"}}
	for name, row := range wrapperRows {
		t[name] = row
	}
	for name, row := range lineRows {
		t[name] = row
	}
	for _, n := range strings.Fields("sh zsh dash ksh ash rbash ksh93 mksh yash hush") {
		t[n] = lineRows["bash"]
	}
	for _, n := range strings.Fields("python python3 python2 pypy pypy3 node nodejs ruby perl php deno bun osascript lua") {
		t[n] = programRows["python"]
	}
	t["."], t["source"] = programRows["."], programRows["."]
	t["git"] = &strictRow{kind: kGit}
	return t
}
