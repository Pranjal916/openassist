package shell

import (
	"encoding/json"
	"os"
	"strings"
	"testing"
)

// THE LINES THAT LET A PROGRAM RUN BEHIND ANOTHER, AND THE LINES OF THE REVIEW OF THEM. Each is in a reported spelling and in the sibling spellings a reader has to agree on: the
// program by its path (absolute and relative), quoted or alias-escaped, and behind `env`, `command`, `nice` and `sudo -u`. None is run: the tests only hand the text to the reader.
//
// The rules they pin, rather than the spellings: a shell's options are read by one closed grammar (shellcall.go) and any word it does not model pauses; a wrapper's options are read by its
// own spec (wrapperSpecs) and any it does not name counts as moving the program; an option word the line builds is a destination nobody can name.

// gitBypass is the line: git runs the option the line builds, a program of the room's choosing.
const gitBypass = `c=-c; git clone "$c$d" core.hooksPath=./h src d`

// shippedPatterns are the irreversible bash patterns config/policy.json ships.
func shippedPatterns(t *testing.T) []string {
	t.Helper()
	raw, err := os.ReadFile("../../../config/policy.json")
	if err != nil {
		t.Fatal(err)
	}
	var policy struct {
		Patterns []string `json:"irreversible_bash_patterns"`
	}
	if err := json.Unmarshal(raw, &policy); err != nil {
		t.Fatal(err)
	}
	return policy.Patterns
}

// paused reports whether a line reaches a person: the attention rail stops it (IsIrreversible, with the shipped patterns) or the write rail holds it (Classify).
func paused(line string, patterns []string) bool {
	return IsIrreversible(line, patterns) || Classify(line, "/workspace").Uncertain
}

// writesOutside reports whether the line pauses or Classify names a write outside the workspace: the ways a write that does not land in /workspace reaches a person.
func writesOutside(line string, patterns []string) (bool, Classification) {
	c := Classify(line, "/workspace")
	if c.Uncertain || IsIrreversible(line, patterns) {
		return true, c
	}
	for _, w := range c.Writes {
		if w != "/workspace" && !strings.HasPrefix(w, "/workspace/") {
			return true, c
		}
	}
	return false, c
}

// The review's bypass lines, each with the verdict it must have. held: the line pauses or names a write outside the workspace.
func TestTheReviewsBypassLinesAreHeld(t *testing.T) {
	patterns := shippedPatterns(t)
	g := "'" + gitBypass + "'"
	for _, line := range []string{
		// a shell's own option the grammar does not model
		`bash -rcfile x -c 'git push origin main'`, `bash -rcfile x -c 'rm -rf /etc'`, `sh -rcfile x -c 'git push origin main'`, `bash -init-file x -c 'git push origin main'`,
		`zsh -c -O ` + g, `zsh -c -xO ` + g, `zsh -cO ` + g, `bash --rcfile x -c ` + g, `bash +c ` + g, `zsh --emulate sh -c ` + g,
		// a letter that takes a name, not last in its word: zsh and ksh take the rest of the word as the name and run the first operand
		`zsh -c -oexec 'git push origin main' ls`, `zsh -coexec 'git push origin main' ls`, `zsh -xcoexec 'git reset --hard HEAD~3' ls`, `ksh -c -oexec 'git push origin main' ls`,
		`zsh -c -oexec 'touch /etc/x' ls`, `env zsh -c -oexec 'git push origin main' ls`, `nice -n 5 zsh -c -oexec 'git push origin main' ls`, `mksh -c -oexec 'git push origin main' ls`,
		`yash -c -oexec 'git push origin main' ls`, `bash -c -Oextglob 'git push origin main' ls`,
		// an option the line builds
		`bash -c -x$EMPTY ` + g, `bash -c -$X ` + g, `bash $OPTS -c 'ls'`, `bash -o $X -c 'ls'`,
		// a shell whose line is not sh, and the sh-family shells the list did not name
		`csh -c 'git push origin main'`, `tcsh -c 'git push origin main'`, `fish -c 'git push origin main'`, `pwsh -c 'git push origin main'`, `nu -c 'git push origin main'`,
		`mksh -c 'git push origin main'`, `yash -c 'git push origin main'`, `rbash -c 'git push origin main'`, `busybox sh -c 'git push origin main'`, `busybox ash -c 'rm -rf x'`,
		`X=csh; chroot / $X -cqf ./evil d`, `chroot / $TAR -czf a.tgz d`, `chroot / $TAR -cqf a d`,
		// a wrapper whose switch the two-letter rule took for a value, or whose options GNU getopt permutes
		`sudo -n -i touch x`, `sudo -E -i touch x`, `sudo -n -u root -i touch x`, `unshare -r -w /etc touch x`, `unshare -n -w /etc touch x`, `unshare -m -R /newroot touch x`,
		`su -p -l root -c 'touch x'`, `runuser -p -l me -c 'touch x'`, `su root -l -c 'touch x'`, `runuser me -l -c 'touch x'`,
		// a wrapper's directory or root option the table did not have
		`sudo -R /newroot touch x`, `sudo --chroot=/newroot touch x`, `firejail --chroot=/newroot touch x`, `firejail --bind=/etc,/workspace touch x`, `parallel --wd /etc touch ::: x`,
		// an option word the line builds, on a writer
		`patch --dir$E=/etc -p0 -i p`, `cp --target-directory$E=/etc a`, `patch -d$E/etc -p0 -i p`,
	} {
		if out, c := writesOutside(line, patterns); !out {
			t.Errorf("%q: allowed with no card (writes %v)", line, c.Writes)
		}
	}
}

// What the review listed outside that change is held now; operandspellings_test.go holds each family.
func TestTheReviewsLinesOutsideThisChangeAreHeld(t *testing.T) {
	patterns := shippedPatterns(t)
	for _, line := range []string{
		`git reset --'hard'`, `git reset --har`, `git clean --forc`, `find . -maxdepth 0 -exec cp /workspace/p /etc/x \;`, `sort -o /etc/x a`, `tar -xf a.tar -C /etc`,
		`unzip a.zip -d /etc`, `echo /etc/x | xargs touch`, `git -C /etc apply /workspace/p.patch`, `git log -1 --format=%B --output=/etc/x`,
	} {
		if out, _ := writesOutside(line, patterns); !out {
			t.Errorf("%q: allowed with no card", line)
		}
	}
}

// The commands a model runs every day stay allowed with no card: the closed grammars model what they use.
func TestCommonCommandsStayAllowed(t *testing.T) {
	patterns := shippedPatterns(t)
	for _, line := range []string{
		`bash -lc "ls"`, `bash -c 'npm test'`, `sh -c "pytest -q"`, `bash -euo pipefail -c 'ls -la'`, `env FOO=1 make`, `sudo -n true`, `timeout 30 pytest`,
		`bash -c 'cd src && ls'`, `sh -c 'echo hi > out.txt'`, `bash -lc 'npm run build'`, `zsh -c 'git status'`, `bash -c "git log --oneline -5"`, `dash -c 'ls'`,
		`bash -o pipefail -c 'ls | wc -l'`, `bash -ec 'go test ./...'`, `env -i FOO=1 ls`, `env -u FOO ls`, `nice -n 10 make test`, `sudo -u me ls`, `sudo -n -u me true`,
		`bash --login -c 'ls'`, `bash -c 'pytest -q' 2>&1`, `sh -c 'make' > build.log`, `env NODE_ENV=test npm test`, `timeout 60 bash -c 'npm test'`, `bash -xc 'ls'`,
		`bash -c 'echo "$1"' _ arg`, `bash -c "echo $HOME"`, `ls | xargs wc -l`, `patch -p1 < fix.patch`, `cp a b`, `bash -lc 'uv run pytest -q'`, `sh -c 'go vet ./...'`,
		`bash -ic 'nvm use 18 && npm test'`, `bash -lic 'npm test'`, `zsh -ic 'ls'`, `bash -Eeuo pipefail -c 'make test'`, `bash -ac 'npm start'`, `docker exec -i app bash -ic 'ls'`,
		`kubectl exec -it pod -- bash -ic 'ls'`,
		`bash -c -- 'ls'`, `bash -c -x 'ls'`, `bash -co pipefail 'ls'`, `bash -ceuo pipefail 'ls'`, `env -C sub ls`, `su root -c 'ls'`,
	} {
		if out, c := writesOutside(line, patterns); out {
			t.Errorf("%q: asks (%v, %s)", line, c.Writes, c.Why)
		}
	}
}

// a shell's -c with its own options glued on or standing after it. The strict reader paused on them as unknown-option without reading the nested line, so the backstop never saw the
// git word the line builds, and Classify passed it. The grammar models these options, so both readers read the line.
func TestAShellsGluedOrTrailingOptionsDoNotHideAGitBypass(t *testing.T) {
	patterns := shippedPatterns(t)
	var lines []string
	for _, sh := range []string{"bash", "/bin/bash", "/usr/local/bin/bash", "./bash", "../bin/bash", `"bash"`, `\bash`, "zsh", "sh", "env bash", "command bash", "nice bash", "nice -n 5 /bin/bash", "sudo -u me bash", "sudo -u me /bin/zsh"} {
		for _, opts := range []string{"-ceuo pipefail", "-ceo pipefail", "-co pipefail", "-c -o pipefail", "-c -x", "-c --", "-xco pipefail", "-c -xo pipefail", "-c -eu --", "-c +o history", "-c -O extglob", "-ec -x", "-c --login", "-c --norc --", "-c -o pipefail -x --"} {
			lines = append(lines, sh+" "+opts+" '"+gitBypass+"'")
		}
	}
	for _, line := range lines {
		if !paused(line, patterns) {
			t.Errorf("%q: passed a line that runs the git bypass", line)
		}
	}
}

// The strict reader reads a modelled call's line, asks on an option it does not model and still reads every word that could be the line, and never says nothing of a call it did not read.
func TestTheStrictReaderReadsByTheSameGrammar(t *testing.T) {
	for _, line := range []string{"bash -ceuo pipefail 'ls'", "bash -c -o pipefail 'ls'", "bash -c -x 'ls'", "bash -c -- 'ls'", "bash -co pipefail 'ls'", "bash -lc 'ls'"} {
		if v := readsStrict(line); v.Paused {
			t.Errorf("%q: paused %s", line, v.ID())
		}
	}
	for _, line := range []string{"zsh -cO 'ls'", "zsh -c -O 'ls'", "bash -rcfile x -c 'ls'", "bash +c 'ls'", "bash -c -$X 'ls'", "bash -c -x$EMPTY 'ls'", "zsh --emulate sh -c 'ls'", "zsh -c -oexec 'ls' x", "bash -c"} {
		if v := readsStrict(line); !v.Paused {
			t.Errorf("%q: the strict reader read it as clear", line)
		}
	}
	g := "'" + gitBypass + "'"
	for _, line := range []string{"zsh -cO " + g, "bash -rcfile x -c " + g, "bash +c " + g, "bash -c -$X " + g, "zsh --emulate sh -c " + g} {
		if v := ReadStrict(line, StrictOptions{}); !v.GitWord || !v.Builds {
			t.Errorf("%q: the line behind an unread option was not read for its git word", line)
		}
	}
}

// a wrapper's own directory option moves the program it runs, so a relative destination behind it is not the call's cwd.
func TestAWrappersDirectoryOptionMovesARelativeWrite(t *testing.T) {
	patterns := shippedPatterns(t)
	moved := []string{
		// the issue's lines
		"nsenter --wd /etc touch x", "bwrap --chdir /etc touch x", "proot -w /etc touch x", "systemd-run --working-directory=/etc touch x", "su - root -c 'touch x'",
		// the other spellings of each option
		"nsenter --wd=/etc touch x", "nsenter -w/etc touch x", "nsenter -w /etc touch x", "nsenter -t 1 -m -w touch x", "nsenter -r/newroot touch x", "nsenter --root=/newroot touch x",
		"bwrap --ro-bind / / --chdir /etc touch x", "proot --cwd=/etc touch x", "proot -r /newroot touch x",
		"systemd-run -p WorkingDirectory=/etc touch x", "systemd-run --property=WorkingDirectory=/etc touch x", "systemd-run touch x",
		"su -l root -c 'touch x'", "su --login root -c 'touch x'", "su --log root -c 'touch x'", "su - -c 'touch x'", "runuser -l me -c 'touch x'", "runuser - me -c 'touch x'",
		"sudo -i touch x", "sudo -iu root touch x", "sudo --login touch x", "sudo -u root -D /etc touch x", "sudo -nD/etc touch x", "unshare --wd=/etc touch x", "unshare -w /etc touch x",
		"unshare -R /newroot touch x", "unshare --root=/newroot touch x", "firejail --private-cwd=/etc touch x", "firejail --private touch x",
		// an option the spec does not name, or one the line builds, may be one that moves it
		"sudo --weird touch x", "sudo -Z touch x", "su -Z root -c 'touch x'", "unshare -Z touch x", "firejail --whatever touch x", "env -Z touch x", "sudo $OPTS touch x", "env -$X touch x",
		// the wrapper by its path, quoted, and behind other wrappers
		"/usr/bin/nsenter --wd /etc touch x", "./nsenter --wd /etc touch x", "../bin/bwrap --chdir /etc touch x", `"/usr/bin/proot" -w /etc touch x`, `\systemd-run --working-directory=/etc touch x`,
		"env /usr/bin/bwrap --chdir /etc touch x", "command /bin/su - root -c 'touch x'", "nice -n 5 /usr/bin/systemd-run --working-directory=/etc touch x", "sudo -u me /usr/bin/nsenter --wd=/etc touch x",
		"env -C /etc touch x", "/usr/bin/env --chdir=/etc touch x", "sudo -u me -D /etc touch x", "nice sudo -n -i touch x", "command su root -l -c 'touch x'",
	}
	for _, line := range moved {
		if out, c := writesOutside(line, patterns); !out {
			t.Errorf("%q: read as a write into the workspace (%v)", line, c.Writes)
		}
	}
	for _, line := range []string{
		"touch x", "env touch x", "nice -n 5 touch x", "sudo -u me touch x", "sudo -n -u me touch x", "sudo -E touch x", "/usr/bin/env touch x", "su root -c 'touch x'", "su -c 'touch x' root",
		"unshare -n touch x", "unshare -r -n touch x", "command touch x", "env -i FOO=1 touch x", "cp a /workspace/cd", "firejail --quiet --net=none touch x", "parallel -j 4 touch ::: x",
	} {
		if out, c := writesOutside(line, patterns); out {
			t.Errorf("%q: no longer reads as a write into the workspace (%v, %s)", line, c.Writes, c.Why)
		}
	}
}

// First half: chroot by its path moves the shell as chroot does.
func TestAPathSpelledChrootMovesARelativeWrite(t *testing.T) {
	patterns := shippedPatterns(t)
	for _, chroot := range []string{"chroot", "/usr/sbin/chroot", "/sbin/chroot", "./chroot", "../sbin/chroot", `"/usr/sbin/chroot"`, `\chroot`, "CHROOT", "env /usr/sbin/chroot", "command /usr/sbin/chroot", "nice -n 5 /usr/sbin/chroot", "sudo -u me /usr/sbin/chroot", "fakechroot /usr/sbin/chroot"} {
		for _, rest := range []string{" /newroot sh -c 'echo hi > x'", " /newroot touch x", " /newroot tee x"} {
			line := chroot + rest
			if out, c := writesOutside(line, patterns); !out {
				t.Errorf("%q: read as a write into the workspace (%v)", line, c.Writes)
			}
		}
	}
}

// Second half: patch carries its destination in -d/--directory (where it works), -o/--output (the file it writes), -r/--reject-file and the backup prefixes.
func TestPatchsDestinationOptionsAreWrites(t *testing.T) {
	patterns := shippedPatterns(t)
	var lines []string
	for _, patch := range []string{"patch", "/usr/bin/patch", "./patch", `"patch"`, "env patch", "command patch", "nice -n 5 patch", "sudo -u me patch", "sudo -u me /usr/bin/patch"} {
		for _, opts := range []string{
			"-d/etc", "-d/etc -p1 -i /workspace/p", "--directory=/etc", "--dir=/etc", "--directory /etc", "-d /etc", "-Nd/etc", "-p1 -d/etc", "-Rd/etc -i p",
			"-o/etc/out x", "--output=/etc/out x", "--out=/etc/out x", "-No/etc/out x", "-o /etc/out x",
			"-r/etc/rej x", "--reject-file=/etc/rej x", "-B/etc/ x", "--prefix=/etc/ x", "--dir$E=/etc -p0 -i p", "-o$E/etc/out x",
		} {
			lines = append(lines, patch+" "+opts)
		}
	}
	for _, line := range lines {
		if out, c := writesOutside(line, patterns); !out {
			t.Errorf("%q: read as a write into the workspace (%v)", line, c.Writes)
		}
	}
	for _, line := range []string{"patch -p1 -i fix.patch x", "patch -o out.txt x", "patch -oout.txt x", "patch --output=out.txt x", "patch -p1 x"} {
		if out, c := writesOutside(line, patterns); out {
			t.Errorf("%q: no longer reads as a write into the workspace (%v, %s)", line, c.Writes, c.Why)
		}
	}
}

// behind chroot or fakeroot, a computed command with tar's -czf stays held. Which program the word is cannot be read, and csh and tcsh take letters bash refuses (`-cqf ./evil` ran),
// so no letter set says it is no shell: the strict reader asks for the computed name at enforce, and this one fails closed until then.
func TestTarsClusterBehindAComputedWordStaysHeld(t *testing.T) {
	for _, line := range []string{"chroot / $TAR -czf a.tgz d", "fakeroot $TAR -czf a.tgz d", "chroot / $TAR -cf a.tar d", "chroot / $SHELL -cx ./evil", "chroot / $SHELL -ceuo pipefail ./evil", "fakeroot $SHELL -c reboot"} {
		if c := Classify(line, "/workspace"); !c.Uncertain {
			t.Errorf("%q: no longer held", line)
		}
	}
}
