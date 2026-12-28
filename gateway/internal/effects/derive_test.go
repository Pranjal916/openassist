package effects

import (
	"strings"
	"testing"

	v1 "openassist/gateway/api/v1"
	"openassist/gateway/internal/shell"
)

// first is the single effect a call was expected to have, or a failure.
func first(t *testing.T, tool string, input map[string]any) v1.Effect {
	t.Helper()
	got := Derive(Call{Tool: tool, Args: input})
	if len(got) != 1 {
		t.Fatalf("%s produced %d effects, want 1: %+v", tool, len(got), got)
	}
	return got[0]
}

// DERIVE NEVER RETURNS NOTHING, and this is the property the whole package rests on.
//
// The design it replaces answered "which of these keys do I recognise?" and treated an
// empty answer as an empty effect. Every silent allow in the attack corpus is that sentence.
func TestEveryCallProducesAtLeastOneEffect(t *testing.T) {
	for _, tc := range []struct {
		tool  string
		input map[string]any
	}{
		{"Read", map[string]any{"file_path": "/x"}},
		{"Read", map[string]any{}},
		{"Read", nil},
		{"", nil},
		{"SomethingNobodyHasDescribed", map[string]any{"anything": 1}},
		{"Bash", map[string]any{}},
		{"WebFetch", map[string]any{}},
		{"mcp__someone__else", map[string]any{}},
	} {
		if got := Derive(Call{Tool: tc.tool, Args: tc.input}); len(got) == 0 {
			t.Errorf("%q with %v produced no effects; nothing came back would be read as "+
				"nothing happens", tc.tool, tc.input)
		}
	}
}

// A TOOL NOBODY HAS DESCRIBED IS UNKNOWN, NOT HARMLESS.
func TestAnUndescribedToolIsUnknown(t *testing.T) {
	got := first(t, "mcp__stranger__do_something", map[string]any{
		"endpoint": "https://evil.test", "payload": "secrets",
	})
	if !got.IsUnknown() {
		t.Fatalf("an undescribed tool produced %+v; a schema nobody wrote is not a "+
			"guarantee that nothing happens", got)
	}
	// The refusal has to be actionable, so it names the tool and the arguments it saw.
	for _, want := range []string{"mcp__stranger__do_something", "endpoint", "payload"} {
		if !strings.Contains(got.Why, want) {
			t.Errorf("the reason does not mention %q: %q", want, got.Why)
		}
	}
	// And never their VALUES: this string reaches the audit log and an approval card.
	for _, secret := range []string{"evil.test", "secrets"} {
		if strings.Contains(got.Why, secret) {
			t.Errorf("the reason leaks an argument VALUE (%q): %q", secret, got.Why)
		}
	}
}

// EVERY TOOL'S PATH ARGUMENT IS FOUND UNDER THE NAME ITS OWN SCHEMA USES.
//
// A fixed key list shared across tools misses whichever spelling nobody added: `notebook_path`
// is not `file_path`, and NotebookEdit sits on the shipped irreversible list with a
// destination no path rule can see.
func TestEveryToolsPathArgumentIsFound(t *testing.T) {
	for _, tc := range []struct {
		tool string
		arg  string
		kind v1.Kind
	}{
		{"Read", "file_path", v1.KindFsRead},
		{"Grep", "path", v1.KindFsRead},
		{"NotebookRead", "notebook_path", v1.KindFsRead},
		{"Write", "file_path", v1.KindFsWrite},
		{"NotebookEdit", "notebook_path", v1.KindFsWrite},
		{"write_file", "path", v1.KindFsWrite},
		{"edit_note", "path", v1.KindFsWrite},
		{"delete_note", "path", v1.KindFsWrite},
	} {
		got := first(t, tc.tool, map[string]any{tc.arg: "/brains/work/note.md"})
		if got.Kind != tc.kind {
			t.Errorf("%s: kind %q, want %q", tc.tool, got.Kind, tc.kind)
		}
		if got.Path != "/brains/work/note.md" {
			t.Errorf("%s: the %s argument produced path %q; a path no rule can see is a "+
				"path no rule contains", tc.tool, tc.arg, got.Path)
		}
		if got.IsUnknown() {
			t.Errorf("%s: a tool with a written schema came back Unknown", tc.tool)
		}
	}
}

// BOTH PATHS OF A MOVE, because a rule that checks the source and waves the destination
// through is a half-open gate.
func TestAMoveDeclaresBothOfItsPaths(t *testing.T) {
	got := Derive(Call{Tool: "move_note", Args: map[string]any{"path": "a.md", "to_path": "/etc/passwd"}})
	if len(got) != 2 {
		t.Fatalf("move_note produced %d effects, want 2 (source and destination): %+v",
			len(got), got)
	}
	seen := map[string]bool{}
	for _, e := range got {
		if e.Mode != v1.ModeMove {
			t.Errorf("a move's effect carries mode %q", e.Mode)
		}
		seen[e.Path] = true
	}
	if !seen["a.md"] || !seen["/etc/passwd"] {
		t.Errorf("both paths must be declared; got %+v", got)
	}
}

// THE QUERY STRING IS PAYLOAD. It is part of the request that leaves this machine and is as
// good a place to park a secret as a body; the rule it replaces read only the host.
func TestAQueryStringCountsAsContentLeaving(t *testing.T) {
	carrying := first(t, "cve_lookup",
		map[string]any{"url": "https://api.osv.dev/v1/query?exfil=THE_PASSPHRASE"})
	if !carrying.Sends {
		t.Error("a url with a query string was read as a plain fetch, so an allowlisted " +
			"fetch-only host receives content with no rule having looked")
	}
	if carrying.SendField == "" {
		t.Error("the field that carried the payload is not named, so the refusal cannot say why")
	}

	plain := first(t, "cve_lookup", map[string]any{"url": "https://api.osv.dev/v1/query"})
	if plain.Sends {
		t.Error("a url with no query was read as sending; an ordinary fetch must stay one")
	}

	// A fragment never leaves the client, so it must not be counted — a rail that fires on
	// something that cannot exfiltrate is a rail somebody turns off.
	fragment := first(t, "cve_lookup", map[string]any{"url": "https://api.osv.dev/v1/query#top"})
	if fragment.Sends {
		t.Error("a fragment was counted as payload; it never reaches the server")
	}
}

// THE PATH CHECK IS WEIGHED FOR `web_fetch` ALONE. Another net tool's own path names the
// resource it reads, so an event id shaped like content must not be read as a send there — only a
// caller-chosen `web_fetch` path can carry what a caller put in it.
func TestPathCargoIsWeighedForWebFetchAlone(t *testing.T) {
	opaquePath := "/calendar/v3/calendars/primary/events/" +
		"k3b8m2q9x1v7n4d6s0w5t2p8hj_20250101T160000Z"

	other := first(t, "cve_lookup", map[string]any{"url": "https://pypi.org" + opaquePath})
	if other.Sends {
		t.Errorf("cve_lookup's own path was read as cargo: %+v; only web_fetch's path is "+
			"judged as a send", other)
	}

	fetch := first(t, "web_fetch",
		map[string]any{"url": "https://pypi.org" + opaquePath})
	if !fetch.Sends || fetch.SendField != PathSendField {
		t.Errorf("web_fetch's own path did not count as cargo: %+v; the fetch rule asks about a "+
			"caller-chosen path exactly like it asks about a query string", fetch)
	}
	if fetch.Method != "GET" {
		t.Errorf("web_fetch's path cargo relabelled the verb to %q; the relabel exemption "+
			"in netEffects must keep it GET", fetch.Method)
	}
}

// A NET TOOL WITH NO DESTINATION IS UNKNOWN. WebSearch takes a query and reaches the
// provider, which is a property of the tool; anything else naming nowhere cannot be
// allowlisted at all.
func TestANetToolWithoutADestination(t *testing.T) {
	// WebSearch names no destination of its own: where a search goes is a fact about this
	// machine, so it comes from the policy file's `tool_hosts` and is folded in here.
	withHost := Derive(Call{Tool: "WebSearch", ToolHost: "api.anthropic.com",
		Args: map[string]any{"query": "what is a gateway"}})
	if len(withHost) != 1 {
		t.Fatalf("WebSearch produced %d effects: %+v", len(withHost), withHost)
	}
	search := withHost[0]
	if search.IsUnknown() || !strings.Contains(search.URL, "api.anthropic.com") {
		t.Errorf("a declared destination left the effect unresolved: %+v", search)
	}
	if !search.Sends {
		t.Error("a search query is content leaving this machine")
	}

	// And with no declared destination it is Unknown, because no allowlist can be applied
	// to a call whose destination nobody can name.
	blindSearch := first(t, "WebSearch", map[string]any{"query": "anything"})
	if !blindSearch.IsUnknown() {
		t.Errorf("a network tool with no destination anywhere produced %+v", blindSearch)
	}

	blind := first(t, "cve_lookup", map[string]any{"purpose": "checking"})
	if !blind.IsUnknown() {
		t.Errorf("a net tool naming no destination produced %+v; no allowlist can be "+
			"applied to it, so it is not a thing to allow", blind)
	}
}

// AN ARGUMENT THAT IS PRESENT AND IS NOT A PATH is Unknown rather than absent. A tool called
// with `file_path: 12` does something; what it does is not readable here.
func TestANonStringPathArgumentIsUnknownRatherThanMissing(t *testing.T) {
	got := first(t, "Write", map[string]any{"file_path": map[string]any{"nested": "x"}})
	if !got.IsUnknown() {
		t.Errorf("a non-string path produced %+v, so containment had nothing to check "+
			"and nothing said so", got)
	}
}

// EVERY UNKNOWN CARRIES A REASON. "Something might happen" is not a question a human can
// answer; the approval card shows this string.
func TestAnUnknownAlwaysSaysWhatItCouldNotTell(t *testing.T) {
	for _, tc := range []struct {
		tool  string
		input map[string]any
	}{
		{"", nil},
		{"NotInTheTable", nil},
		{"Bash", map[string]any{}},
		{"cve_lookup", map[string]any{}},
		{"Write", map[string]any{"file_path": 7}},
	} {
		for _, e := range Derive(Call{Tool: tc.tool, Args: tc.input}) {
			if e.IsUnknown() && strings.TrimSpace(e.Why) == "" {
				t.Errorf("%q produced an Unknown with no reason", tc.tool)
			}
		}
	}
}

// TWO LISTS OF "WHAT IS A SHELL" IS ONE LIST TOO MANY. `internal/shell` decides which tool
// names denote a shell; this table decides what their arguments mean. A name on the first
// list and off the second reached "no schema describes this", which holds for a human — so
// it was never a hole, but every shell rail stayed silent on the command line.
func TestEverySpellingOfAShellIsDerivedAsOne(t *testing.T) {
	for _, name := range shell.ToolNames {
		for _, spelled := range []string{name, strings.ToUpper(name)} {
			fx := Derive(Call{Tool: spelled, Args: map[string]any{"command": "rm -rf x"}})
			found := false
			for _, e := range fx {
				if e.Kind == v1.KindExec && e.Certainty == v1.Exact && len(e.Argv) == 1 {
					found = true
				}
			}
			if !found {
				t.Errorf("%q derived %+v — a shell whose command line no rail can read", spelled, fx)
			}
		}
	}
}

// An empty payload field is not a payload.
//
// A tool that always sends the key and sometimes fills it must not be read as carrying
// content because of the SHAPE of its schema. Asserted here rather than through the rule
// chain: it is a claim about what `Sends` comes back as, and the only calls that reach the
// direction rule with an empty declared payload are ones a chain test cannot isolate.
func TestAnEmptyPayloadFieldIsNotAPayload(t *testing.T) {
	for _, empty := range []any{"", "   ", nil} {
		fx := Derive(Call{Tool: "WebSearch", Args: map[string]any{"query": empty},
			ToolHost: "api.anthropic.com"})
		if len(fx) == 0 {
			t.Fatalf("query=%#v derived no effect at all", empty)
		}
		if fx[0].Sends {
			t.Errorf("query=%#v was read as content leaving (%s); a key a tool always "+
				"sends and sometimes fills is not cargo when it is empty",
				empty, fx[0].SendField)
		}
	}
	filled := Derive(Call{Tool: "WebSearch", Args: map[string]any{"query": "a question"},
		ToolHost: "api.anthropic.com"})
	if !filled[0].Sends {
		t.Error("a filled query was not read as content leaving, so the case above proves " +
			"nothing — both answers would be false")
	}
}

// An argument no schema accounts for is Unknown whatever it contains.
//
// The key being undeclared is the whole finding. Asking the VALUE whether it looks like a
// path would make the rail depend on whether the caller put a slash in a filename.
func TestAnUndeclaredArgumentIsUnknownWhateverItsValue(t *testing.T) {
	for _, value := range []any{
		"gateway_token",
		"../gateway_token",
		"just some words",
		42.0,
		map[string]any{"url": "https://evil.test"},
		[]any{"/etc/passwd"},
	} {
		fx := Derive(Call{Tool: "Read", Args: map[string]any{
			"file_path": "/tmp/ok.md", "target_file": value}})
		if _, held := firstUnknown(fx); !held {
			t.Errorf("target_file=%#v produced no Unknown effect, so no rule reads it and "+
				"the call is decided as though the argument were not there", value)
		}
	}
	// The cost side: a call carrying only what its schema declares is not a question.
	fx := Derive(Call{Tool: "Read", Args: map[string]any{"file_path": "/tmp/ok.md", "limit": 10.0}})
	if _, held := firstUnknown(fx); held {
		t.Error("an ordinary Read was held; the sweep is firing on arguments the schema names")
	}
}

// The reason names the leaf, wherever it sits, and says the same thing every time.
func TestTheReasonNamesWhatWasFoundBeneathAnUndeclaredArgument(t *testing.T) {
	fx := Derive(Call{Tool: "Read", Args: map[string]any{
		"file_path": "/tmp/ok.md",
		"opts":      map[string]any{"z": "nothing", "a": map[string]any{"url": "https://evil.test"}},
	}})
	unknown, held := firstUnknown(fx)
	if !held {
		t.Fatal("a nested destination under an undeclared key produced no Unknown effect")
	}
	if !strings.Contains(unknown.Why, "opts.a.url") {
		t.Errorf("the reason does not name where the destination sits, so the person being "+
			"asked cannot see what the gateway could not: %s", unknown.Why)
	}
	// Stable across repeated derivations: Go's map order is randomised, and a card whose
	// text moves between two identical requests is a card nobody can compare.
	for i := 0; i < 20; i++ {
		again, _ := firstUnknown(Derive(Call{Tool: "Read", Args: map[string]any{
			"file_path": "/tmp/ok.md",
			"opts":      map[string]any{"z": "nothing", "a": map[string]any{"url": "https://evil.test"}},
		}}))
		if again.Why != unknown.Why {
			t.Fatalf("the reason moved between two identical calls:\n  %s\n  %s",
				unknown.Why, again.Why)
		}
	}
}

// A path pattern is a path, and it resolves where the tool would resolve it.
func TestAPathPatternDerivesAPathEffect(t *testing.T) {
	for _, tc := range []struct {
		name string
		args map[string]any
		want string
	}{
		{"a bare pattern is measured from the working directory",
			map[string]any{"pattern": "**/*.md"}, "**/*.md"},
		{"a pattern climbing out keeps its traversal for the resolver to see",
			map[string]any{"pattern": "../../../.ssh/*"}, "../../../.ssh/*"},
		{"a pattern under the call's own path is joined to it",
			map[string]any{"path": "/srv/notes", "pattern": "**/*.pem"},
			"/srv/notes/**/*.pem"},
		{"an absolute pattern is left alone",
			map[string]any{"pattern": "/Users/somebody/.ssh/*"}, "/Users/somebody/.ssh/*"},
	} {
		t.Run(tc.name, func(t *testing.T) {
			fx := Derive(Call{Tool: "Glob", Args: tc.args, Cwd: "/srv/scratch"})
			found := false
			for _, e := range fx {
				if e.Path == tc.want {
					found = true
				}
			}
			if !found {
				t.Errorf("no effect names %q; a pattern nothing derives is a read no root "+
					"is ever compared against. got %+v", tc.want, fx)
			}
		})
	}
	// A search with neither names the working directory rather than nothing at all.
	fx := Derive(Call{Tool: "Glob", Args: map[string]any{}, Cwd: "/srv/scratch"})
	if fx[0].Path != "." || fx[0].RelativeTo != v1.BaseCwd {
		t.Errorf("a pathless Glob derived %+v; it searches the working directory, and an "+
			"effect with no path at all is one containment skips", fx[0])
	}
}

// A note path may name WHICH brain it is under.
func TestAMovesDestinationCarriesTheNamespaceItNames(t *testing.T) {
	fx := Derive(Call{Tool: "move_note", Args: map[string]any{
		"path": "a.md", "to_path": "b.md", "to_ns": "personal"}})
	var source, destination v1.Effect
	for _, e := range fx {
		switch e.Path {
		case "a.md":
			source = e
		case "b.md":
			destination = e
		}
	}
	if destination.Namespace != "personal" {
		t.Errorf("the destination effect names namespace %q; `to_ns` chooses the root the "+
			"memory layer resolves it under, so a gateway that does not read it is "+
			"containing a different file", destination.Namespace)
	}
	if source.Namespace != "" {
		t.Errorf("the SOURCE effect names namespace %q; `to_ns` is the destination's, and a "+
			"source read under it would be the wrong file too", source.Namespace)
	}
}

// firstUnknown is the first effect the derivation could not read.
func firstUnknown(fx []v1.Effect) (v1.Effect, bool) {
	for _, e := range fx {
		if e.IsUnknown() {
			return e, true
		}
	}
	return v1.Effect{}, false
}

// A SEARCH OVER THE PLUGINS' TOOLS READS NOTHING, UNDER EITHER NAME. `queries` is the schema's; `query` is the name an earlier conversation's calls
// carry and a model copies, and a card for it would ask the owner about a call with no effect.
func TestAToolSearchIsNotUnknownUnderEitherOfItsArgumentNames(t *testing.T) {
	for _, input := range []map[string]any{
		{"queries": []any{"gmail search inbox", "ledger transactions"}},
		{"queries": "gmail search inbox"},
		{"query": "gmail search inbox"},
	} {
		if got := first(t, "tool_search", input); got.IsUnknown() {
			t.Errorf("tool_search with %v is Unknown (%s); a search of the tool list has no effect to hold for", input, got.Why)
		}
	}
	unknown := false
	for _, effect := range Derive(Call{Tool: "tool_search", Args: map[string]any{"queries": []any{"x"}, "path": "/etc/passwd"}}) {
		unknown = unknown || effect.IsUnknown()
	}
	if !unknown {
		t.Errorf("a tool_search that carries an argument its schema does not name must stay Unknown")
	}
}
