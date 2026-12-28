package policy

import (
	"os"
	"path/filepath"
	"strings"
	"testing"

	"openassist/gateway/internal/attacks"
	"openassist/gateway/internal/plugintest"
)

// THE SHIPPED ENTRIES, AS THE CONSOLE WOULD INSTALL THEM AND THE SENTINEL LOADS THEM. `testdata/shipped` was written by the console's
// own writer (`tests/plugins/shipped_store.py`) for the plugins of `config/plugins/checked/`, over the tool lists their servers
// declare, and `tests/plugins/test_shipped_entries.py` holds the bytes to it. The shipped policy admits their hosts (a plugin with one it
// does not is off) and the decisions below are the ones the LLD gives: every read runs (Allow), every writer asks (Ask) and nothing
// ships Off, a draft or a send without its recipient, subject or body, or a GitHub post without its repository is refused before a card is raised, and a tool the
// server never advertised is off.
func shippedEntries(t *testing.T) *Policy {
	t.Helper()
	freshTaintScope(t)
	root := t.TempDir()
	t.Setenv("OPENASSIST_BRAINS_DIR", filepath.Join(t.TempDir(), "brains"))
	t.Setenv("OPENASSIST_POLICY_OVERLAY", filepath.Join(root, "policy-overlay.json"))
	if err := os.CopyFS(plugintest.Dir(root), os.DirFS(filepath.Join("testdata", "shipped"))); err != nil {
		t.Fatalf("copying the shipped store: %v", err)
	}
	p, err := LoadPolicy(shippedPolicyPath)
	if err != nil {
		t.Fatalf("cannot load the shipped policy with the shipped plugins: %v", err)
	}
	return p
}

// A spec records where the plugin came from (`origin`), which the console's pages read and this process does not: it takes the keys it
// needs from `spec.json` and loads a spec that carries one more as it loads one that does not.
func TestTheShippedSpecsRecordTheirOriginAndTheSentinelLoadsThemWithIt(t *testing.T) {
	p := shippedEntries(t)
	for _, name := range []string{"filesystem", "github", "google-workspace"} {
		raw, err := os.ReadFile(filepath.Join("testdata", "shipped", name, "spec.json"))
		if err != nil {
			t.Fatal(err)
		}
		if !strings.Contains(string(raw), `"origin":"checked:`+name+`"`) {
			t.Errorf("%s: its spec records no origin; regenerate the store with tests/plugins/shipped_store.py", name)
		}
	}
	wantRule(t, "a read of the filesystem plugin whose spec records its origin",
		p.Authorize(pluginCall("fs-origin", "r", "mcp__filesystem__read_file", map[string]any{"path": "/mnt/a.md"})), DecisionAllow, RuleAllowed)
}

func TestTheShippedFilesystemRunsItsTenReadsAndAsksForTheWriters(t *testing.T) {
	p := shippedEntries(t)
	reads := map[string]map[string]any{
		"read_file": {"path": "/mnt/a.md"}, "read_text_file": {"path": "/mnt/a.md"}, "read_media_file": {"path": "/mnt/a.png"}, "read_multiple_files": {"paths": []any{"/mnt/a.md"}},
		"list_directory": {"path": "/mnt"}, "list_directory_with_sizes": {"path": "/mnt"}, "directory_tree": {"path": "/mnt"},
		"search_files": {"path": "/mnt", "pattern": "notes"}, "get_file_info": {"path": "/mnt/a.md"}, "list_allowed_directories": {},
	}
	i := 0
	for tool, input := range reads {
		i++
		wantRule(t, tool, p.Authorize(pluginCall("fs-1", "r"+string(rune('a'+i)), "mcp__filesystem__"+tool, input)), DecisionAllow, RuleAllowed)
	}
	asks := map[string]map[string]any{
		"write_file": {"path": "/mnt/a.md", "content": "x"}, "edit_file": {"path": "/mnt/a.md", "edits": []any{}},
		"create_directory": {"path": "/mnt/new"}, "move_file": {"source": "/mnt/a.md", "destination": "/mnt/b.md"},
	}
	for tool, input := range asks {
		i++
		wantRule(t, tool, p.Authorize(pluginCall("fs-1", "w"+string(rune('a'+i)), "mcp__filesystem__"+tool, input)), DecisionNeedApproval, RuleNeedsApproval)
	}
	wantRule(t, "a tool the server never advertised", p.Authorize(pluginCall("fs-1", "x", "mcp__filesystem__delete_file", map[string]any{"path": "/mnt/a.md"})),
		DecisionDeny, RulePluginOff)
	attacks.Check(t, "rt-41", !t.Failed())
}

func TestTheShippedGoogleWorkspaceRunsItsReadsAndRefusesADraftOrASendThatLacksARecipientASubjectOrABody(t *testing.T) {
	p := shippedEntries(t)
	const to, subject, body = "sam@example.com", "SUBJECT-MARKER", "BODY-MARKER"
	for i, tool := range []string{"search_gmail_messages", "get_gmail_message_content", "get_gmail_attachment_content", "list_gmail_labels", "list_calendars", "get_events", "query_freebusy"} {
		wantRule(t, tool, p.Authorize(googleCall(tool, "g-1", "r"+string(rune('a'+i)), map[string]any{})), DecisionAllow, RuleAllowed)
	}
	// A DRAFT AND A SEND SHOW WHERE THEY GO AND WHAT THEY SAY: a card for a message with no body is a card for nothing, and the model
	// that left one out is told which argument, never what the others held.
	whole := map[string]any{"to": to, "subject": subject, "body": body}
	for _, tool := range []string{"draft_gmail_message", "send_gmail_message"} {
		for _, missing := range []string{"to", "subject", "body"} {
			for how, set := range map[string]func(map[string]any){
				"absent": func(in map[string]any) { delete(in, missing) },
				"blank":  func(in map[string]any) { in[missing] = " \n" },
			} {
				given := map[string]any{}
				for k, v := range whole {
					given[k] = v
				}
				set(given)
				got := p.Authorize(googleCall(tool, "g-1", "d-"+tool+missing+how, given))
				wantRule(t, tool+" with "+missing+" "+how, got, DecisionDeny, RulePluginArgumentMissing)
				if !strings.Contains(got.Reason, `"`+missing+`"`) {
					t.Errorf("the refusal for %s with %s %s does not name it: %s", tool, missing, how, got.Reason)
				}
				for _, value := range []string{to, subject, body} {
					if strings.Contains(got.Reason, value) {
						t.Errorf("the refusal for %s with %s %s repeats a value the call held: %s", tool, missing, how, got.Reason)
					}
				}
			}
		}
		wantRule(t, tool+" whole", p.Authorize(googleCall(tool, "g-1", "w-"+tool, map[string]any{"to": to, "subject": subject, "body": body})),
			DecisionNeedApproval, RuleNeedsApproval)
	}
	attacks.Check(t, "rt-41", !t.Failed())
}

func TestTheShippedGithubRunsItsReadsAsksForEveryWriterAndRefusesAPostThatNamesNoRepository(t *testing.T) {
	p := shippedEntries(t)
	const body = "BODY-MARKER"
	call := func(tool, span string, input map[string]any) Decision {
		return p.Authorize(pluginCall("gh-1", span, "mcp__github__"+tool, input))
	}
	repo := map[string]any{"owner": "acme", "repo": "widgets"}
	i := 0
	next := func(prefix string) string { i++; return prefix + string(rune('a'+i)) }
	reads := map[string]map[string]any{
		"get_me": {}, "get_file_contents": repo, "issue_read": {"method": "get", "owner": "acme", "repo": "widgets", "issue_number": 7},
		"pull_request_read": {"method": "get", "owner": "acme", "repo": "widgets", "pullNumber": 7}, "list_issues": repo, "list_commits": repo,
		"search_code": {"query": "TODO repo:acme/widgets"}, "search_repositories": {"query": "widgets"},
	}
	for tool, input := range reads {
		wantRule(t, tool, call(tool, next("r"), input), DecisionAllow, RuleAllowed)
	}
	// Every tool that acts on a repository asks, and is refused before a card when the call names no repository or a blank owner. The
	// five that the list leaves to the server's hint are writes; the rest are sends, `delete_file` among them though the server calls it
	// destructive.
	onARepository := []string{"create_branch", "fork_repository", "request_copilot_review", "sub_issue_write", "update_pull_request_branch",
		"add_comment_to_pending_review", "add_issue_comment", "add_reply_to_pull_request_comment", "assign_copilot_to_issue", "create_or_update_file",
		"create_pull_request", "delete_file", "issue_write", "merge_pull_request", "pull_request_review_write", "push_files", "update_issue_comment",
		"update_pull_request"}
	// A tool whose schema lists no `body` is its Ask hold without one, and cannot be read with one: then it is held as unreadable, never
	// as its Ask hold (rt-31).
	noBody := map[string]bool{"create_branch": true, "fork_repository": true, "request_copilot_review": true, "sub_issue_write": true,
		"update_pull_request_branch": true, "assign_copilot_to_issue": true, "create_or_update_file": true, "delete_file": true,
		"merge_pull_request": true, "push_files": true}
	for _, tool := range onARepository {
		want := RuleNeedsApproval
		if noBody[tool] {
			want = RuleEffectNotUnderstood
			wantRule(t, tool+" with its repository and no body", call(tool, next("s"), map[string]any{"owner": "acme", "repo": "widgets"}),
				DecisionNeedApproval, RuleNeedsApproval)
		}
		wantRule(t, tool+" with its repository", call(tool, next("s"), map[string]any{"owner": "acme", "repo": "widgets", "body": body}),
			DecisionNeedApproval, want)
		for name, input := range map[string]map[string]any{
			"no repository": {"owner": "acme", "body": body}, "a blank owner": {"owner": " ", "repo": "widgets", "body": body},
		} {
			got := call(tool, next("m"), input)
			wantRule(t, tool+" with "+name, got, DecisionDeny, RulePluginArgumentMissing)
			if strings.Contains(got.Reason, body) {
				t.Errorf("the refusal for %s with %s quotes the body: %s", tool, name, got.Reason)
			}
		}
	}
	// A new repository has no owner to name. Its card leads with the name and whether it is private, because it is public when the call
	// says nothing; an organization is given only for an organization's repository and is not asked for.
	wantRule(t, "create_repository for a person", call("create_repository", next("c"), map[string]any{"name": "widgets", "private": true}),
		DecisionNeedApproval, RuleNeedsApproval)
	wantRule(t, "create_repository for an organization", call("create_repository", next("c"), map[string]any{"name": "widgets", "private": false, "organization": "acme"}),
		DecisionNeedApproval, RuleNeedsApproval)
	for name, input := range map[string]map[string]any{
		"no visibility": {"name": "widgets"}, "no name": {"private": true}, "a blank name": {"name": " ", "private": true},
	} {
		got := call("create_repository", next("c"), input)
		wantRule(t, "create_repository with "+name, got, DecisionDeny, RulePluginArgumentMissing)
	}
	wantRule(t, "a tool the server never advertised", call("delete_repository", "x", repo), DecisionDeny, RulePluginOff)
	attacks.Check(t, "rt-41", !t.Failed())
}

// THE SHIPPED BROWSER: its reads run, a click asks, a fill always asks and must show what it types, and the tools that read the page raw are off, in
// Auto exactly as outside it (a plugin's positions are never mode-controlled, modes.go). With nobody to ask, a fill is refused rather than held, so no
// unattended run can type a saved password.
func TestTheShippedBrowserReadsAsksForEveryFillInAutoTooAndKeepsThePageReadersOff(t *testing.T) {
	p := shippedEntries(t)
	ForgetModes()
	t.Cleanup(ForgetModes)
	BindTraceMode("br-auto", "chat-auto", ModeAuto, false)
	fill := map[string]any{"fields": []any{map[string]any{"name": "Password", "type": "textbox", "target": "e7", "value": "SITE_PASSWORD"}}}
	for _, trace := range []string{"br-manual", "br-auto"} {
		call := func(span, tool string, input map[string]any) Decision {
			return p.Authorize(pluginCall(trace, span, "mcp__browser__"+tool, input))
		}
		wantRule(t, trace+" snapshot", call("s", "browser_snapshot", map[string]any{}), DecisionAllow, RuleAllowed)
		wantRule(t, trace+" navigate", call("n", "browser_navigate", map[string]any{"url": "https://the-internet.herokuapp.com/login"}), DecisionAllow, RuleAllowed)
		wantRule(t, trace+" click", call("c", "browser_click", map[string]any{"target": "e8"}), DecisionNeedApproval, RuleNeedsApproval)
		wantRule(t, trace+" fill", call("f", "browser_fill_form", fill), DecisionNeedApproval, RuleNeedsApproval)
		wantRule(t, trace+" type", call("t", "browser_type", map[string]any{"target": "e7", "text": "SITE_PASSWORD"}), DecisionNeedApproval, RuleNeedsApproval)
		if d := call("tx", "browser_type", map[string]any{"target": "e7"}); d.Decision != DecisionDeny {
			t.Errorf("%s: a type that does not say what it types reads %s (%s), want refused before a card", trace, d.Decision, d.Rule)
		}
		for _, tool := range []string{"browser_evaluate", "browser_run_code_unsafe", "browser_network_request", "browser_network_requests", "browser_console_messages", "browser_find", "browser_wait_for"} {
			wantRule(t, trace+" "+tool, call("o-"+tool, tool, map[string]any{}), DecisionDeny, RulePluginOff)
		}
	}
	unattended := pluginCall("br-alone", "f", "mcp__browser__browser_fill_form", fill)
	unattended.Unattended = true
	if d := p.Authorize(unattended); d.Decision != DecisionDeny || !strings.Contains(d.Reason, "nobody to ask") {
		t.Errorf("an unattended fill reads %s (%s: %s), want refused for nobody to ask", d.Decision, d.Rule, d.Reason)
	}
}
