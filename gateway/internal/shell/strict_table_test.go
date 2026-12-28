package shell

import (
	"sort"
	"strings"
	"testing"
)

// strictTestOptions is what a gateway's child environment gives: HOME and TMPDIR, and nothing else.
func strictTestOptions() StrictOptions {
	env := map[string]string{"HOME": "/home/room", "TMPDIR": "/tmp/room"}
	return StrictOptions{Env: func(name string) (string, bool) { v, ok := env[name]; return v, ok }}
}

func readsStrict(line string) StrictVerdict { return ReadStrict(line, strictTestOptions()) }

// Every row carries the lines it is weighed by: a `pass` line is read to the end and a `pause` line is not. A row is a reviewer's one question against one man page.
func TestEveryRowsExamplesHold(t *testing.T) {
	seen := map[*strictRow]bool{}
	checked := 0
	run := func(name string, row *strictRow) {
		if seen[row] {
			return
		}
		seen[row] = true
		for _, line := range row.pass {
			checked++
			if v := readsStrict(line); v.Paused {
				t.Errorf("row %s: %q should be read to the end, paused with %s", name, line, v.ID())
			}
		}
		for _, line := range row.pause {
			checked++
			if v := readsStrict(line); !v.Paused {
				t.Errorf("row %s: %q should pause and was read to the end", name, line)
			}
		}
		// A row with nothing to weigh it by would pass this test without being tested: a data row has a use that passes; every other kind has a use that passes and one that pauses
		// (a program row has no use that passes but a description of itself, and `.` none at all).
		switch {
		case len(row.pass) == 0 && row.kind != kProgram && row.kind != kGit:
			t.Errorf("row %s has no line that passes", name)
		case len(row.pause) == 0 && row.kind != kData && row.kind != kGit:
			t.Errorf("row %s has no line that pauses", name)
		}
	}
	names := make([]string, 0, len(strictTable))
	for name := range strictTable {
		names = append(names, name)
	}
	sort.Strings(names)
	for _, name := range names {
		run(name, strictTable[name])
	}
	for name, row := range gitSubs {
		run("git "+name, row)
	}
	if checked < 400 {
		t.Errorf("only %d example lines were checked: the table has lost its examples", checked)
	}
}

// A data row's example is a use of its own program, and a name is on the table once: a later row of the same name would replace it unseen, so each list is checked against what the
// table holds.
func TestTheDataRowsAreOneEachAndNotReplaced(t *testing.T) {
	check := func(list, prefix string, held func(string) *strictRow) {
		seen := map[string]bool{}
		for _, example := range strings.Split(strings.TrimSpace(list), "\n") {
			words := strings.Fields(example)
			name := words[0]
			if seen[name] {
				t.Errorf("%s%s is listed twice", prefix, name)
			}
			seen[name] = true
			if row := held(name); row == nil || row.kind != kData {
				t.Errorf("%s%s is a data row that another row replaced", prefix, name)
			} else if len(row.pass) != 1 || row.pass[0] != prefix+example {
				t.Errorf("%s%s: the row's example is %q", prefix, name, row.pass)
			}
		}
	}
	check(dataRows, "", func(n string) *strictRow { return strictTable[n] })
	check(gitDataRows, "git ", func(n string) *strictRow { return gitSubs[n] })
	for name := range gitOptionSubs {
		if gitSubs[name].kind == kData {
			t.Errorf("git %s is both a data row and an options row", name)
		}
	}
}

// The two programs the table once listed as data rows that run a command on an option of their own are options rows.
func TestSplitAndInstallAreNotDataRows(t *testing.T) {
	for _, name := range []string{"split", "install"} {
		if row := strictTable[name]; row == nil || row.kind != kOptions {
			t.Errorf("%s is not an options row", name)
		}
	}
	for _, line := range []string{`split --filter='sh -c "rm x"' f`, `split --filter=./x f`, `install --strip-program=./x a b`, `install -s --strip-program=sh a b`} {
		if v := readsStrict(line); !v.Paused || v.Reason != ReasonExecOption {
			t.Errorf("%q: %s", line, v.ID())
		}
	}
}
