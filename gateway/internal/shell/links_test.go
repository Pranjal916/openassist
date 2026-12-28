package shell

import (
	"slices"
	"testing"
)

// LinkPlaces reads every operand of a link maker as target and link, a relative one against the cwd and against the place of the
// link, and refuses to place what the line computes, feeds or moves away from.
func TestLinkPlacesReadsEveryLinkTheLineMakes(t *testing.T) {
	for _, tc := range []struct {
		cmd  string
		want []string // every one must be among the places
	}{
		{"ln -s .. /w/x", []string{"/", "/w/x"}},
		{"ln -sfn ../lib q/x", []string{"/w/lib", "/w/sub/lib", "/w/sub/q/x"}},
		{"ln -st /w/d ../etc", []string{"/w/d", "/w/etc"}},
		{"ln --target-directory=/w/d -s ../etc", []string{"/w/etc"}},
		{"ln -sS ~ ../x y", []string{"/w/x", "/w/sub/y"}},
		{"cp -rs /etc x", []string{"/etc"}},
		{"cp --sym /etc x", []string{"/etc"}},
		{"cp -al /etc x", []string{"/etc"}},
		{"strace -f ln -s /etc x", []string{"/etc"}},
		{"bash -c 'ln -s /etc x'", []string{"/etc"}},
		{"link /etc/passwd x", []string{"/etc/passwd"}},
	} {
		got, ok := LinkPlaces(tc.cmd, "/w/sub")
		if !ok {
			t.Errorf("%q: not placed; want %v", tc.cmd, tc.want)
			continue
		}
		for _, w := range tc.want {
			if !slices.Contains(got, w) {
				t.Errorf("%q: places %v; want %s among them", tc.cmd, got, w)
			}
		}
	}
	for _, cmd := range []string{"ln -s $D x", "ln -s \"$(pwd)\" x", "ln -s -t$D /etc", "ls | xargs ln -s", "find . -exec ln -s /etc {} ;",
		"cd .. && ln -s etc x", "cp $OPTS /etc x", "ln -s ../* x"} {
		if _, ok := LinkPlaces(cmd, "/w/sub"); ok {
			t.Errorf("%q was placed; the line computes, feeds or moves away from where its link points", cmd)
		}
	}
	// Not links: a copy, and a line with no link maker.
	for _, cmd := range []string{"cp -r /etc x", "cp -St bak dir a", "rm -rf build", "echo hi > x"} {
		if got, ok := LinkPlaces(cmd, "/w/sub"); !ok || len(got) > 0 {
			t.Errorf("%q places %v (placed %v); it makes no link", cmd, got, ok)
		}
	}
}
