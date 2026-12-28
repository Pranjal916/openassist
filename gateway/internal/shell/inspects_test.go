package shell

import "testing"

// Manual mode's line (policy `manual-asks`): a pure read runs, anything that writes or runs another program asks.
func TestOnlyInspectsReadsTheLineNotItsSpelling(t *testing.T) {
	for _, line := range []string{
		"ls", "ls -la demo-env", "cat README.md", "head -5 a.txt | grep -n foo", "find . -name '*.md' -type f", "wc -l *.py",
		"git status", "git log --oneline -5", "git diff --stat HEAD~1", "git --no-pager show HEAD", "cd sub && ls", "pwd",
		"grep -rn TODO . 2>/dev/null", "cat a.txt | tr a-z A-Z | cut -c1-10", "echo hi",
	} {
		if !OnlyInspects(line) {
			t.Errorf("%q should run in Manual: it only reads", line)
		}
	}
	for _, line := range []string{
		"mkdir notes", "touch a", "echo hi > a.txt", "cat a >> b", "ls; rm -rf x", "cat $(rm -rf x)", "python3 x.py", "./tool --help",
		"find . -delete", "find . -exec rm {} \\;", "find . -exec cat {} \\;", "find *", "git commit -m x", "git diff --output=x",
		"git diff --out=x", "git log --ext-diff", "git -c alias.x=!sh x", "sort -o x y", "ls() { rm -rf x; }; ls", "FOO=1 ls",
		"/bin/ls", "\\rm x", "env ls", "xargs cat", "tee a", "ls | tee a", "printf -v x hi", "cat <(rm x)", "", "ls '",
		"git diff $X", "find $D -name x",
	} {
		if OnlyInspects(line) {
			t.Errorf("%q should ask in Manual: it writes, runs a program or cannot be read", line)
		}
	}
}

// A line that sets a git setting itself is not a read: it outranks the runner's own (`core/runner/protocol.py`, GIT_FORCED).
func TestOnlyInspectsHoldsALineThatSetsAGitSetting(t *testing.T) {
	for _, line := range []string{
		"git -c core.fsmonitor=./x status", "git -c core.pager=./x log", "git --config-env=core.pager=P log", "git -c diff.external=./x diff",
		"GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=core.fsmonitor GIT_CONFIG_VALUE_0=./x git status", "GIT_CONFIG_PARAMETERS=x git diff",
		"GIT_CONFIG_KEY_0=core.fsmonitor git status", "env GIT_CONFIG_COUNT=1 git status", "export GIT_CONFIG_COUNT=1; git status",
		"GIT_EXTERNAL_DIFF=./x git diff", "GIT_PAGER=./x git log", "git diff --ext-diff", "git log -p --textconv", "git status --no-ext-diff=x",
	} {
		if OnlyInspects(line) {
			t.Errorf("%q should ask in Manual: it sets a git setting that can name a program", line)
		}
	}
}
