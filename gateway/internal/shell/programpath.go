package shell

import "strings"

// systemProgramDirs are the absolute directories every `$PATH` already carries. A program
// named by one of these in full is not hiding anything the bare name would not also hide —
// `/bin/ls` and `ls` resolve to the same file — so a path landing here is classified by its
// basename exactly as a bare name is.
var systemProgramDirs = []string{
	"/usr/bin/", "/bin/", "/usr/local/bin/", "/usr/sbin/", "/sbin/",
}

// isUnreadableProgramPath reports whether a command word names its program by a path this
// classifier cannot follow, rather than by a bare name the shell resolves through `$PATH`.
// The same fact as a script file handed to a shell or interpreter: `./x`, `../x`, `x/y`,
// `~/x` and an absolute path outside systemProgramDirs can each be a file the room itself
// just wrote, and nothing here reads it before it runs. A bare name at least has to resolve
// through `$PATH`, which the pattern list watches; a path sidesteps that list.
func isUnreadableProgramPath(word string) bool {
	trimmed := strings.TrimPrefix(strings.Trim(word, `"'`), `\`)
	// A word ending in `/` names a directory, not a program: the shell refuses to exec one.
	// `find … -exec mv {} kept/ \;` hands `kept/` to the command `-exec` runs; without this, a destination directory
	// misread as the program would hold a rename that `mv -n` already proved cannot clobber.
	if trimmed == "" || strings.HasSuffix(trimmed, "/") {
		return false
	}
	if !strings.Contains(trimmed, "/") {
		return false
	}
	for _, dir := range systemProgramDirs {
		if rest, ok := strings.CutPrefix(trimmed, dir); ok && rest != "" && !strings.Contains(rest, "/") {
			return false
		}
	}
	return true
}
