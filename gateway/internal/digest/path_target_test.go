package digest

import (
	"strings"
	"testing"
)

// An approval card must show the real target of the action: a file write's card read "/«redacted».txt"
// because a path with mixed case and digits matched the unlabelled-token rule whole. These are paths a person has; every
// one must reach the card, and the audit line, as it is.
var realisticPaths = []string{
	"/Users/owner/Documents/uxcheck-deny-test.txt",
	"/mnt/Documents/Notes2024/Q3Report/summary.md",
	"/home/sam/Projects/OpenAssist2026/frontend/src/App.tsx",
	"~/Documents/Reports/2025/Form2Files/EmployerCopy2.pdf",
	"/data/Photos/2024-07-14/IMG_4821.HEIC",
	"/Users/owner/Library/Mobile Documents/com~apple~CloudDocs/Budget2026v2.xlsx",
	"/srv/backups/vm/vzdump-qemu-100-2026_01_01-03_00_01.vma.zst",
	"/workspace/MyThesisDraft2024/Chapter3/Figures/Figure3b-results.png",
	"/workspace/MyThesisDraft2024/Chapter3/Figures/Fig3b_ResultsV2.png", // 17 letters, 10 in words before the extension counted
	"C:/Users/owner/OneDrive/Documents/Invoice2025Q4March.docx",
	"/mnt/notes/Daily/2025/01/2025-01-01.md",
	"/home/ana/code/openassist/core/security/approval_card.py",
	"/Volumes/External4TB/Music/Albums/Radiohead/OKComputer1997/01Airbag.flac",
	"/mnt/data/IoT/Controller2025/configuration.yaml",
	"/Users/owner/Desktop/Screenshot2025-01-01at9.41.03AM.png",
	"/projects/Client42/Proposals/ProposalV3Final/Proposal_v3_FINAL2.pdf",
	"./reports/AnnualReport2025Draft/AppendixB2Tables.csv",
	"/mnt/Documents/uxcheck1/uxcheck-deny-test.txt",
	"/var/lib/openassist/Spaces/Kitchen2026/Recipes/Lasagna4Ways.txt",
	"/Users/owner/Documents/Reports/Results2025Oct/Report_Panel_10142025.pdf",
	"/home/ana/Pictures/Travel/Trip2025/Hills/DSC09123.JPG",
}

func TestACardShowsTheRealPathOfAWrite(t *testing.T) {
	for _, path := range realisticPaths {
		for _, key := range []string{"path", "file_path"} {
			input := map[string]any{key: path, "content": "hello"}
			if got := Action("mcp__filesystem__write_file", input); !strings.Contains(got, path) {
				t.Errorf("the card lost the path %q: %q", path, got)
			}
			if got := Of("mcp__filesystem__write_file", input); !strings.Contains(got, path) {
				t.Errorf("the audit line lost the path %q: %q", path, got)
			}
		}
		if got := Of("Bash", map[string]any{"command": "cat " + path}); strings.Contains(got, "redacted") {
			t.Errorf("a command naming %q was redacted: %q", path, got)
		}
	}
}

// A token inside a path is still a token: the segment that is one goes, and the rest of the path and its file name stay.
func TestATokenInsideAPathIsHiddenAndTheFileNameStays(t *testing.T) {
	token := strings.Repeat("aB3dE5fG7hJ9", 3) // built at run time: no secret-shaped literal in the tree
	got := Action("write_file", map[string]any{"path": "/mnt/notes/" + token + "/today.txt", "content": "x"})
	if strings.Contains(got, token) {
		t.Fatalf("the token in the path was shown: %q", got)
	}
	if !strings.Contains(got, "/mnt/notes/«redacted»/today.txt") {
		t.Fatalf("the path around the token was lost: %q", got)
	}
}

// A file name is not a host: an accented one in a field that names a path reaches the card readable and with no lookalike notice;
// the same name in a command, and a file name that mixes scripts in a path field, are still spelled out under the notice.
func TestAnAccentedFileNameInAPathFieldIsReadableAndHostsStayStrict(t *testing.T) {
	name := "/home/u/caf\u00e9-menu.pdf"
	for _, key := range []string{"path", "file_path", "notebook_path", "out_dir"} {
		got := Action("write_file", map[string]any{key: name, "content": "x"})
		if !strings.Contains(got, name) || strings.Contains(got, LookalikeNotice) {
			t.Errorf("%s: the file name was not left readable: %q", key, got)
		}
	}
	if got := ActionLeadingIn("write_file", map[string]any{"path": "a.txt", "content": "x"}, nil, name); !strings.Contains(got, name) {
		t.Errorf("the working directory was not left readable: %q", got)
	}
	// `.zip` is a top-level domain, so "café-menu.zip" can be a host; `.pdf` is none, so "café-menu.pdf" cannot (fileNamed).
	if zip := "/home/u/caf\u00e9-menu.zip"; strings.Contains(Action("Bash", map[string]any{"command": "cat " + zip}), zip) {
		t.Errorf("a command's dotted token that can be a host was let off: %q", Action("Bash", map[string]any{"command": "cat " + zip}))
	}
	mixed := Action("write_file", map[string]any{"path": "/home/u/c\u0430f\u00e9-menu.pdf", "content": "x"})
	if !strings.Contains(mixed, "c\\u0430f\\u00e9-menu.pdf") || !strings.Contains(mixed, LookalikeNotice) {
		t.Errorf("a mixed-script file name was not spelled out: %q", mixed)
	}
	if got := Action("web_fetch", map[string]any{"url": "https://ex\u00e1mple.com/caf\u00e9-menu.pdf"}); !strings.Contains(got, "ex\\u00e1mple.com (xn--exmple-qta.com)") {
		t.Errorf("a host was let off: %q", got)
	}
}

// AN ACCENTED FILE NAME IS READABLE WHEREVER IT STANDS: a mail that attaches or names "été-menu.pdf", a `paths` list, a search
// pattern. Each showed escapes under the lookalike notice, though no host can end in `.pdf`. A host beside it, an ending that is a
// top-level domain, and a mixed script are still spelled out.
func TestAnAccentedFileNameIsReadableOnAnyCardAndAHostBesideItIsNot(t *testing.T) {
	cv := "\u00e9t\u00e9-menu.pdf"
	for _, call := range []struct {
		tool  string
		input map[string]any
	}{
		{"mcp__filesystem__read_multiple_files", map[string]any{"paths": []any{"/home/u/" + cv, "/home/u/lettre.pdf"}}},
		{"mcp__workspace__send_gmail_message", map[string]any{"to": "sam@example.com", "subject": "CV", "body": "Voici mon " + cv,
			"attachments": []any{"/home/u/" + cv}}},
		{"mcp__filesystem__search_files", map[string]any{"path": "/home/u", "pattern": "*" + strings.TrimSuffix(cv, ".pdf") + ".PDF"}},
		{"Bash", map[string]any{"command": "cat /home/u/" + cv}},
	} {
		got := Action(call.tool, call.input)
		if strings.Contains(got, `\u00e9`) || strings.Contains(got, LookalikeNotice) {
			t.Errorf("%s: an accented file name was spelled out: %q", call.tool, got)
		}
	}
	for _, value := range []string{"\u00e9t\u00e9-menu.zip", "p\u00e0ypal.com", "m\u0435nu.pdf", "sam@ex\u00e1mple.pdf", "https://p\u00e0ypal.com/" + cv} {
		got := Action("mcp__workspace__send_gmail_message", map[string]any{"to": "sam@example.com", "subject": "CV", "body": "see " + value})
		if !strings.Contains(got, LookalikeNotice) || strings.Contains(got, value) {
			t.Errorf("%q was let off: %q", value, got)
		}
	}
}

// A path field is let off only when its value is anchored as a local path: a host written as an scp target, a network path, a leading
// dotted name or a bare host in a path-named field is still spelled out under the notice, as on any other card.
func TestAHostInAPathFieldIsStillSpelledOut(t *testing.T) {
	host := "exámple.com"
	for _, value := range []string{"exạmple.com:/etc/x", host + ":repo.git", "//" + host + "/share/x", `\\` + host + `\share\x`,
		host + "/install.sh", host, host + ":8080/x"} {
		got := Action("copy_file", map[string]any{"source": value, "destination": "/tmp/x"})
		if !strings.Contains(got, LookalikeNotice) || strings.Contains(got, value) {
			t.Errorf("%q: the host was let off: %q", value, got)
		}
	}
}
