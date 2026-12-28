package shell

import "slices"

// segmentTexts are the commands the parser found in a line, one string each (words and redirections on a line), for the tests that ask what the line was cut into.
func segmentTexts(line string) []string {
	segments, _ := readSegments(line, 0)
	var out []string
	for _, seg := range segments {
		out = append(out, seg.text())
	}
	return out
}

// lineChangesEnv is changesDangerousEnv over the segments IsIrreversible reads, and nothing else it asks. A line the parser cannot read is one that pauses for another reason, and counts.
func lineChangesEnv(line string) bool {
	segments, why := readSegments(line, 0)
	return why != "" || slices.ContainsFunc(segments, changesDangerousEnv)
}
