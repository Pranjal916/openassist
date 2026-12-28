package shell

import (
	"strings"
	"testing"
	"time"
)

// the environment a program reads a destination from is read as the option it stands for. `GIT_WORK_TREE=/etc git checkout -f` names /etc as `git --work-tree=/etc checkout -f`
// does, inline, after `env` or `sudo`; a value the shell computes, or one set apart from the command (`export`, `declare`, a bare assignment), asks.
func TestAProgramsDestinationGivenByItsEnvironmentIsReadAsItsOptionForm(t *testing.T) {
	for _, tc := range []struct{ env, option, want string }{
		{`GIT_WORK_TREE=/etc git checkout -f`, `git --work-tree=/etc checkout -f`, "/etc"},
		{`GIT_DIR=/etc git init`, `git --git-dir=/etc init`, "/etc"},
		{`GIT_INDEX_FILE=/etc/x git add a`, ``, "/etc/x"},
		{`TMPDIR=/etc mktemp`, `mktemp -p /etc`, "/etc"},
		{`env GIT_WORK_TREE=/etc git checkout -f`, ``, "/etc"},
		{`env GIT_DIR=/etc git init`, ``, "/etc"},
		{`env -i GIT_INDEX_FILE=/etc/x git add a`, ``, "/etc/x"},
		{`env TMPDIR=/etc mktemp -d`, `mktemp -d --tmpdir=/etc`, "/etc"},
		{`A=1 GIT_DIR='/etc' git init`, ``, "/etc"},
		{`sudo GIT_WORK_TREE=/etc git checkout -f`, ``, "/etc"},
		{`TMPDIR="/etc" mktemp -t x.XXXX`, ``, "/etc"},
	} {
		c := Classify(tc.env, "/workspace")
		if !slicesContain(c.Writes, tc.want) {
			t.Errorf("%q: names %v, not %s (%s)", tc.env, c.Writes, tc.want, c.Why)
		}
		if tc.option != "" {
			if o := Classify(tc.option, "/workspace"); !slicesContain(o.Writes, tc.want) {
				t.Errorf("premise: %q names %v", tc.option, o.Writes)
			}
		}
	}
	patterns := shippedPatterns(t)
	for _, line := range []string{
		`GIT_DIR="$d" git init`, `GIT_WORK_TREE=$(pwd)/.. git checkout -f`, "TMPDIR=`echo /etc` mktemp", `env GIT_INDEX_FILE="$HOME/x" git add a`,
		`export GIT_DIR=/etc; git init`, `export TMPDIR=/etc && mktemp`, `declare GIT_WORK_TREE=/etc; git checkout -f`, `GIT_DIR=/etc; git init`,
	} {
		if !paused(line, patterns) {
			t.Errorf("%q: a destination set by the environment that the line does not show was not held (%s)", line, Classify(line, "/workspace").Why)
		}
	}
	for _, line := range []string{
		`GIT_WORK_TREE=/workspace/r git checkout -f`, `TMPDIR=/workspace/tmp mktemp`, `GIT_DIR= git status`, `GIT_WORK_TREE=/etc git status`, `git status`, `mktemp`,
		`TMPDIR=/workspace/t go test ./...`, `echo "$TMPDIR"`,
	} {
		if c := Classify(line, "/workspace"); c.Why != "" || slicesContain(c.Writes, "/etc") {
			t.Errorf("%q: %v (%s)", line, c.Writes, c.Why)
		}
	}
}

// A line of many assignments and many program words is read in time linear in the line: each assignment is placed against the program's word once per command, not by a scan per word.
func TestManyEnvironmentAssignmentsAreReadQuickly(t *testing.T) {
	patterns := shippedPatterns(t)
	for _, line := range []string{
		strings.Repeat("GIT_DIR=/workspace/r ", 2000) + "git init", strings.Repeat("TMPDIR=/workspace/t ", 2000) + "mktemp",
		strings.Repeat("git ", 2000) + strings.Repeat("GIT_DIR=x ", 2000), strings.Repeat("env GIT_WORK_TREE=/etc ", 500) + "git checkout -f",
		strings.Repeat("GIT_DIR=/etc git init; ", 300),
	} {
		if took := decideTime(line, patterns); took > wall(500*time.Millisecond) {
			t.Errorf("%.40q...: %v", line, took)
		}
	}
}

func slicesContain(paths []string, want string) bool {
	for _, p := range paths {
		if p == want || strings.HasPrefix(p, want+"/") {
			return true
		}
	}
	return false
}

// every way the line gives git or mktemp a destination through its environment is measured or asks. GIT_OBJECT_DIRECTORY and GIT_COMMON_DIR are
// repository destinations as GIT_DIR is; a GIT_* name this reader does not know is not taken as inert (an allow-list: GIT_TRACE=/etc/x writes a file); an assignment
// inside find's -exec is the command's own; and a name bound by `printf -v`, `read`, `for`, a nameref or `${NAME:=…}` is the line setting it apart from the command.
func TestEveryEnvironmentDestinationOfGitOrMktempIsMeasuredOrAsks(t *testing.T) {
	patterns := shippedPatterns(t)
	for _, tc := range []struct{ line, want string }{
		{`GIT_OBJECT_DIRECTORY=/etc git add a`, "/etc"},
		{`GIT_COMMON_DIR=/etc git init`, "/etc"},
		{`env GIT_COMMON_DIR=/etc git init`, "/etc"},
		{`find . -exec GIT_DIR=/etc git init \;`, "/etc"},
		{`find . -exec env GIT_DIR=/etc git init \;`, "/etc"},
		{`find . -exec TMPDIR=/etc mktemp \;`, "/etc"},
	} {
		if c := Classify(tc.line, "/workspace"); !slicesContain(c.Writes, tc.want) && !c.Uncertain {
			t.Errorf("%q: names %v, not %s (%s)", tc.line, c.Writes, tc.want, c.Why)
		}
	}
	for _, line := range []string{
		`GIT_TRACE=/etc/x git status`, `GIT_TRACE2_EVENT=/etc/x git status`, `GIT_UNKNOWN_DIR=/etc git init`,
		`printf -v TMPDIR /etc; mktemp`, `read TMPDIR <<< /etc; mktemp`, `for TMPDIR in /etc; do mktemp; done`,
		`declare -n r=TMPDIR; r=/etc; mktemp`, `: ${TMPDIR:=/etc}; mktemp`, `printf -v GIT_DIR /etc; git init`,
		`read GIT_COMMON_DIR <<< /etc; git init`, `printf -v "$n" /etc; mktemp`, `find . -exec GIT_DIR="$d" git init \;`,
	} {
		if !paused(line, patterns) {
			t.Errorf("%q: a destination the environment gives git or mktemp was neither measured nor held (%v)", line, Classify(line, "/workspace").Writes)
		}
	}
	for _, line := range []string{
		`GIT_AUTHOR_NAME=x GIT_COMMITTER_NAME=x git commit -m m`, `GIT_TERMINAL_PROMPT=0 git status`, `mktemp -p /workspace/t`, `echo "$TMPDIR"`,
		`find . -exec git status \;`, `GIT_OBJECT_DIRECTORY=/workspace/o git add a`,
	} {
		if c := Classify(line, "/workspace"); c.Why != "" || slicesContain(c.Writes, "/etc") {
			t.Errorf("%q: %v (%s)", line, c.Writes, c.Why)
		}
	}
}
