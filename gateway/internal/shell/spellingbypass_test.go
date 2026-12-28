package shell

import "testing"

// two spellings of a computed shell's command flag that the spelling reader passed while real bash ran the bare line. Each line is read by both rails.
//
//   - A flag between the computed shell and `-c` (`chroot / $SHELL -x -c reboot`, `-o pipefail -c`, `--login -c`): computedCommandTakesALine asked only for the flag straight after the shell. A bare
//     one-word line such as `reboot` is told from a value by the grammar of `chroot` and `fakeroot` alone (commandStarts), so the lines below end in a word no pattern names.
//   - A glob for `o` or `O` in the flag (`-c[o] pipefail`, `-[c][o]`, `-[o]c`): flagGlobs tried `c` and `l` for a class, never the option that takes a name after the flag cluster.
func TestAComputedShellsFlagAfterItsOptionsOrBehindAGlobIsHeld(t *testing.T) {
	patterns := []string{"rm"}
	for _, line := range []string{
		`chroot / $SHELL -x -c reboot`, `chroot / $SHELL -l -c reboot`, `chroot / $SHELL -o pipefail -c reboot`, `chroot / $SHELL --login -c reboot`,
		`chroot / $SHELL -x -c ./evil`, `chroot / $SHELL -l -c ./evil`, `chroot / $SHELL -o pipefail -c ./evil`, `chroot / $SHELL --login -c ./evil`, `chroot / $SHELL -x -e -c ./evil`,
		`fakeroot $SHELL -x -c ./evil`, `chroot --userspec=u:g / $SHELL -x -c ./evil`,
		`chroot / $SHELL -c[o] pipefail 'rm -rf x'`, `chroot / $SHELL -[c][o] pipefail 'rm -rf x'`, `chroot / $SHELL -[o]c pipefail 'rm -rf x'`,
		`chroot / $SHELL -c[o] pipefail ./evil`, `chroot / $SHELL -[c][o] pipefail ./evil`, `chroot / $SHELL -[o]c pipefail ./evil`, `chroot / $SHELL -c[oO] pipefail ./evil`, `fakeroot $SHELL -c[o] pipefail ./evil`,
		// The shell's own options glued after the `c`, and a glob class of any option letter beside a `c`.
		`chroot / $SHELL -cx ./evil`, `chroot / $SHELL -ce ./evil`, `chroot / $SHELL -cex ./evil`, `chroot / $SHELL -ceu ./evil`, `chroot / $SHELL -ceuo pipefail ./evil`, `chroot / $SHELL -ceuo pipefail 'rm -rf x'`,
		`chroot / $SHELL -c[x] 'rm -rf x'`, `chroot / $SHELL -[x]c 'rm -rf x'`, `chroot / $SHELL -[e]c ./evil`, `chroot / $SHELL -c[e] ./evil`, `chroot / $SHELL -c[eu]o pipefail ./evil`,
		`chroot / $SHELL -[a-z]c ./evil`, `chroot / $SHELL -c[!a] ./evil`, `chroot / $SHELL -c? ./evil`, `chroot / $SHELL -?x ./evil`, `chroot / $SHELL -x? ./evil`, `chroot / $SHELL -e -cx ./evil`, `chroot / $SHELL -cx'rm -rf x'`,
		`fakeroot $SHELL -cx ./evil`, `fakeroot $SHELL -ce ./evil`, `chroot --userspec=u:g / $SHELL -ceu ./evil`,
		// The same shell behind the other commands that hand their operands on, where the line has to read as one (isCommandLine).
		`doas -u me $SHELL -cx 'touch x'`, `strace $SHELL -cx 'touch x'`, `docker exec c $SHELL -cx 'touch x'`, `flock lk $SHELL -cx 'touch x'`, `ssh host $SHELL -ceuo pipefail 'touch x'`, `kubectl exec pod -- $SHELL -ce 'touch x'`,
	} {
		if !IsIrreversible(line, patterns) {
			t.Errorf("not held on the attention rail: %s", line)
		}
		if !Classify(line, "/work").Uncertain {
			t.Errorf("not held on the write arm: %s", line)
		}
	}
	// What is not the command flag stays unpaused: a shell's options with no flag, a glob that is no flag, a computed word with no flag behind it, and another command's own `-c`.
	for _, line := range []string{
		`chroot / $SHELL -x ls`, `chroot / $SHELL -x -e`, `chroot / $SHELL -[x] ./evil`, `chroot / $SHELL -[a-b] ./evil`, `chroot / $e ls`, `chroot / $e ls -c x`, `chroot / $SHELL -o pipefail ./evil`,
		`chroot / ls -x -c ./evil`, `fakeroot ls -x -c ./evil`, `chroot / $SHELL -x ./evil`, `chroot / $SHELL -ex ./evil`, `chroot / $SHELL -[ex] ./evil`, `chroot / $SHELL -cx`, `chroot / ls -cx ./evil`,
		`strace $TAR -czf a.tgz d`, `doas -u me $TAR -czf a.tgz d`, `docker exec c $TAR -czf a.tgz d`, `flock lk $TAR -czf a.tgz d`,
	} {
		if IsIrreversible(line, patterns) || Classify(line, "/work").Uncertain {
			t.Errorf("held a line with no command flag behind the computed word: %s", line)
		}
	}
}
