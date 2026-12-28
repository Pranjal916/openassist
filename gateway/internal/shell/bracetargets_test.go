package shell

import (
	"slices"
	"testing"
)

// bash brace-expands the target of a redirection: `echo x > polic{y..y}.json` writes policy.json (real bash 3.2 and 5.2), and `> out{1,2}` is an ambiguous redirect it refuses. The write targets
// are the target as written and every word it expands to, so the self-write rail compares the file that is opened, whichever spelling asked for it.
func TestABraceExpansionInARedirectionTargetIsSpelledOut(t *testing.T) {
	for line, want := range map[string][]string{
		`echo x > polic{y..y}.json`:         {"/w/policy.json"},
		`echo x >> {a..a}/f`:                {"/w/a/f"},
		`echo x > out{1,2}`:                 {"/w/out1", "/w/out2"},
		`ls > a{b,c}d 2>&1`:                 {"/w/abd", "/w/acd"},
		`echo x &> log{1..1}.txt`:           {"/w/log1.txt"},
		`echo x > {a..a}{b..b}`:             {"/w/ab"},
		`cat < in > polic{y..y}.json`:       {"/w/policy.json"},
		`{ echo x; } > polic{y..y}.json`:    {"/w/policy.json"},
		`echo $(echo x > polic{y..y}.json)`: {"/w/policy.json"},
		`env -i echo x > polic{y..y}.json`:  {"/w/policy.json"},
		`echo x > ~/polic{y..y}.json`:       nil,
	} {
		got := WriteTargets(line, "/w")
		for _, w := range want {
			if !slices.Contains(got, w) {
				t.Errorf("%s: the expanded target %s is not a write target (%q)", line, w, got)
			}
		}
	}
	// A `${…}` is no brace expansion, and a target with no expansion is itself.
	for line, want := range map[string]string{`echo x > ${HOME}/f`: "/f", `echo x > f{1}`: "/w/f{1}", `echo x > plain.txt`: "/w/plain.txt", `echo x > "a{b,c}"`: "/w/a{b,c}"} {
		got := WriteTargets(line, "/w")
		if len(got) == 0 || !slices.ContainsFunc(got, func(g string) bool { return g == want || want == "/f" && len(g) > 2 && g[len(g)-2:] == "/f" }) {
			t.Errorf("%s: the target is not read as written (%q)", line, got)
		}
	}
}
