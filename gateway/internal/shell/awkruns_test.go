package shell

import "testing"

// An awk program that runs a command or writes a file pauses; one that only reads does not (awkruns.go). Closed from the documented open gaps
// (opengaps_test.go) after a review ran `awk 'BEGIN{system("rm -rf x")}'` with no card.
func TestAnAwkProgramThatRunsACommandPausesAndAReadDoesNot(t *testing.T) {
	for _, line := range []string{
		`awk 'BEGIN{system("rm -rf x")}'`, `awk 'BEGIN{system("reboot")}'`, `gawk '{print | "sh"}' f`, `mawk '{"ls" | getline x}' f`, `awk '{print > "/etc/x"}' f`,
		`awk -f p.awk f`, `awk --file=p.awk f`, `gawk -i inplace '{print}' f`, `gawk '@load "x"' f`, `awk "$prog" f`, `awk -- 'BEGIN{system("id")}'`, `ls | awk`,
		`awk 'n++ / 2; system("id"); y = 1 / 2' f`,
	} {
		if !IsIrreversible(line, nil) {
			t.Errorf("an awk program that runs a command did not pause: %s", line)
		}
	}
	for _, line := range []string{
		`awk '{print $1}' f`, `awk -F: '{print $1 "x"}' f`, `awk -v n=1 '{print n}' f`, `awk 'BEGIN{n=0} /a|b/ {n++} END{print n}' f`, `awk '$1 > 5 {print $1}' f`,
		`ls -la | awk '{print $5}'`, `awk --version`, `awk -F, -- '{print $2}' f.csv`,
	} {
		if IsIrreversible(line, nil) {
			t.Errorf("an awk program that only reads paused: %s", line)
		}
	}
}
