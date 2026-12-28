package shell

import (
	"slices"
	"strings"
	"testing"
)

// The deny rails answer a line the parser refused as NamesPath always has: it is read as written. A line that names the policy file or a denied tool is refused instead of falling to the
// hold an owner's tap satisfies. One line for each way a line is refused.
func TestAnUnreadableLineNamingAGuardedFileOrToolIsHeldByTheDenyRails(t *testing.T) {
	const cwd = "/etc/cfg"
	unreadable := map[string]string{
		"an unterminated quote":     "echo 'never closed",
		"an unterminated command":   "echo $(ls",
		"a keyword to close":        "done",
		"a carriage return":         "echo a\\\r\n",
		"a NUL":                     "echo a\x00b",
		"a comment touching a word": "arr=(a)#x;",
		"a comment with a continue": "echo a # c \\\n",
		"a line past the bound":     "echo " + strings.Repeat("a", maxLineBytes) + " ",
		"too many parentheses":      strings.Repeat("(", maxParens+1) + " ",
		"nesting past the bound":    strings.Repeat("echo $(", maxNestDepth+2) + " ",
	}
	for name, head := range unreadable {
		for _, line := range []string{head + " > policy.json", head + " >policy.json", head + " >> /etc/cfg/policy.json", head + " ; tee ./policy.json"} {
			if _, why := readSegments(line, 0); why == "" {
				t.Errorf("%s: the line was read, so the pin tests nothing: %.60q", name, line)
				continue
			}
			if got := WriteTargets(line, cwd); !slices.Contains(got, "/etc/cfg/policy.json") {
				t.Errorf("%s: an unreadable line that names the policy file wrote nowhere the rail can see (%q)", name, got)
			}
		}
		for _, line := range []string{head + " curl https://x.test", head + " ; /usr/bin/curl x", head + " | ssh h"} {
			if _, why := readSegments(line, 0); why == "" {
				t.Errorf("%s: the line was read, so the pin tests nothing: %.60q", name, line)
				continue
			}
			if !NamedBy(line, []string{"curl", "wget", "nc", "telnet", "ftp", "ssh"}) {
				t.Errorf("%s: an unreadable line that names a denied tool was not named: %.80q", name, line)
			}
		}
		// An unreadable line that names neither is named by nothing and writes nowhere the rail knows: the hold of the other rules answers it.
		quiet := head + " ls notes.md"
		if got := WriteTargets(quiet, cwd); slices.Contains(got, "/etc/cfg/policy.json") {
			t.Errorf("%s: a line that names no guarded file named one: %q", name, got)
		}
		if NamedBy(quiet, []string{"curl", "wget", "nc", "telnet", "ftp", "ssh"}) {
			t.Errorf("%s: a line that names no denied tool was named", name)
		}
	}
}

// The words of a line the parser refused are cut at every operator and quote, so a name glued to one is still a word.
func TestAnUnreadableLineNamesWhatIsGluedToAnOperator(t *testing.T) {
	const cwd = "/etc/cfg"
	tools := []string{"curl", "wget", "nc", "telnet", "ftp", "ssh"}
	for _, line := range []string{
		`echo $(curl https://e.com 'unclosed`, `x=1;curl https://e.com 'unclosed`, `echo a&&curl https://e.com 'unclosed`, `echo a|curl https://e.com 'unclosed`, `x=$(curl https://e.com) 'unclosed`,
		`env -S'curl https://e.com' 'unclosed`, "echo `curl https://e.com 'unclosed", `echo a;curl https://e.com 'unclosed`, `(curl https://e.com 'unclosed`, `echo a||curl https://e.com 'unclosed`,
		`echo "$(curl https://e.com" 'unclosed`, `echo a<(curl https://e.com 'unclosed`,
	} {
		if _, why := readSegments(line, 0); why == "" {
			t.Errorf("the line was read, so the pin tests nothing: %s", line)
			continue
		}
		if !NamedBy(line, tools) {
			t.Errorf("an unreadable line with a denied tool glued to an operator was not named: %s", line)
		}
	}
	for _, line := range []string{
		`echo x 2>/etc/cfg/policy.json 'unclosed`, `echo x > "/etc/cfg/policy.json"'unclosed`, `echo x 2>>/etc/cfg/policy.json $(`, `echo x {fd}>policy.json 'unclosed`, `echo x &>policy.json 'unclosed`,
		`echo x >|policy.json 'unclosed`, `echo x 1>policy.json 'unclosed`, `echo x>policy.json 'unclosed`, `echo x;>policy.json 'unclosed`, `echo x >'/etc/cfg/policy.json'"unclosed`,
	} {
		if _, why := readSegments(line, 0); why == "" {
			t.Errorf("the line was read, so the pin tests nothing: %s", line)
			continue
		}
		if got := WriteTargets(line, cwd); !slices.Contains(got, "/etc/cfg/policy.json") {
			t.Errorf("an unreadable line with the policy file glued to a redirection did not write it (%q): %s", got, line)
		}
	}
}

// A negated class is bash's `[!x]`, which Go's matcher reads as a class holding `!`: NamesPath, the self-write rail and the names behind a wrapper rewrite it to `[^x]` before any match, so
// `cat gateway_toke[!x]` names the token the way `cat gateway_toke[^x]` does (real bash expanded each).
func TestANegatedGlobClassIsReadTheWayBashReadsIt(t *testing.T) {
	guarded := []string{"/etc/cfg/gateway_token"}
	for _, line := range []string{`cat /etc/cfg/gateway_toke[!x]`, `cat /etc/cfg/gateway_toke[^x]`, `cat /etc/cfg/[!a]ateway_token`, `cat /etc/cfg/gateway_t[!a-b]ken`} {
		if _, found := NamesPath(line, "/work", guarded); !found {
			t.Errorf("a negated class hid the guarded file from NamesPath: %s", line)
		}
	}
	if _, found := NamesPath(`cat /etc/cfg/gateway_toke[!n]`, "/work", guarded); found {
		t.Error("a negated class that excludes the last letter named the token")
	}
	for pattern, want := range map[string]bool{`/bin/[!a]m`: true, `/bin/r[!x]`: true, `/bin/[^a]m`: true, `/bin/[!r]m`: false, `/bin/r[!m]`: false, `/[!a]*/rm`: true, `[!a]*`: false,
		// The rest of bash's class dialect: a `]` right after the opening is a member, `[:name:]` is a set, an unclosed `[` is a plain one (real bash expanded each of the first four to /bin/rm).
		`/bin/[]r]m`: true, `/bin/[!]x]m`: true, `/bin/[[:lower:]]m`: true, `/bin/r[![:digit:]]`: true, `/bin/[]x]m`: false, `/bin/[[:upper:]]m`: false, `/bin/[![:alpha:]]m`: false, `/bin/[^]r]m`: false,
		`/bin/[[:alpha:][:digit:]]m`: true, `/bin/[[:nosuch:]]m`: false, `/bin/r[m`: false, `/bin/r[`: false} {
		if got := GlobMatch(pattern, "/bin/rm"); got != want {
			t.Errorf("GlobMatch(%q, /bin/rm) = %v, want %v", pattern, got, want)
		}
	}
}
