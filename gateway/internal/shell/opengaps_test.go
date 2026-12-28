package shell

import "testing"

// The gaps the package documents (the "What it does not close" list at the top of shell.go), pinned so the list stays true: each line runs a command (the first of each pair ran its marker or
// its program in real bash) and nothing pauses it. A line that starts to pause here is a gap closed, and the list is to be edited.
func TestTheDocumentedOpenGapsAreStillOpen(t *testing.T) {
	patterns := []string{"rm", "git push"}
	for _, line := range []string{
		// A program told to run a command by an option or an escape.
		`tar -cf x.tar --to-command='sh -c reboot' f`, `tar -I 'sh -c reboot' -cf x.tar f`, `tar -cf x.tar f --checkpoint=1 --checkpoint-action=exec='sh -c reboot'`, `less '+!reboot' f`,
		`man -P 'sh -c reboot' ls`, `vim -c '!reboot' f`, `sed 's/x/y/e' f`, `zip -T -TT 'sh -c reboot' x.zip f`, `PS4='$(reboot)' bash -x -c ls`,
		// A program with a language of its own, and a command kept to run later.
		`trap 'reboot' EXIT`, `bind -x '"a":reboot'`,
		// A command name that is only computed, behind a wrapper whose options are not read: the word is an argument as often as a name.
		`echo y | xargs -n1 $x`, `chroot / "$prog" x`, `flock lk $cmd x`,
		// A bare one-word line after `-c` behind a command with no grammar here: the shape of `strace -o "$log" -c ls`.
		`strace -f $SHELL -c reboot`, `flock lk $SHELL -c reboot`,
		// A `$(` the line assembles (across words, through a variable, from a command or a file) and then evaluates as arithmetic or as a name: no word holds it whole (the rule in parse.go reads a
		// word). Each ran its marker in real bash 3.2 and 5.2.
		`x='a['; x+='$(rm -rf y)]'; echo $((x))`, `d='$'; x="a[${d}(rm -rf y)]"; echo $((x))`, `x=$(printf 'a[%s(rm -rf y)]' '$'); echo $((x))`, `x=$(cat f); echo $((x))`, `read x < f; echo $((x))`,
		// A computed word where a git subcommand's option stands, a name the line does not assign (the environment, an earlier call): the shape of `git clone "$url" "$dir"`, which must pass.
		`git clone "$c" core.hooksPath=./h src d`, `git fetch "$o" 'rm -rf y' origin`,
		// A repository the room wrote: its configuration, named by GIT_DIR or written to .git/config first.
		`GIT_DIR=./evil git status`, `echo '[alias] x = !rm -rf y' >> .git/config; git x`,
	} {
		if IsIrreversible(line, patterns) {
			t.Errorf("a documented open gap paused: update the list at the top of shell.go: %s", line)
		}
	}
}
