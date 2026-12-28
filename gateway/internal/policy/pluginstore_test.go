package policy

import (
	"os"
	"path/filepath"
	"slices"
	"strings"
	"testing"

	"openassist/gateway/internal/plugintest"
)

// A SETTINGS BODY HOLDS EXACTLY THE KEYS THE CONSOLE WRITES: one more, one fewer, or a key spelled in another case is a file the
// console did not write, and the plugin is off.
func TestASettingsBodyHoldsExactlyTheKeysTheConsoleWrites(t *testing.T) {
	google := plugintest.Google()
	_, root := loadStore(t, google)
	whole := plugintest.Body(plugintest.ReadFile(t, root, "google-workspace", "settings.json"))
	for name, edit := range map[string]func(string) string{
		"a key the console never writes": func(s string) string { return strings.Replace(s, `"files":[]`, `"files":[],"owner":"me"`, 1) },
		"a key left out":                 func(s string) string { return strings.Replace(s, `"files":[],`, ``, 1) },
		"a key in another case":          func(s string) string { return strings.Replace(s, `"tools":{`, `"Tools":{`, 1) },
	} {
		plugintest.Tamper(t, root, "google-workspace", "settings.json", plugintest.SealText(edit(whole)))
		p := &Policy{EgressAllowlist: []string{"gmail.googleapis.com", "www.googleapis.com"}}
		if err := p.LoadPlugins(plugintest.Dir(root)); err != nil {
			t.Fatal(err)
		}
		if got := lookup(t, p, searchTool); got.posture != postureOff || !strings.Contains(got.why, "settings.json") {
			t.Errorf("%s: the tool reads as %q (%s), want the plugin off", name, got.posture, got.why)
		}
	}
}

// THE STORE'S FILES ARE POLICY INPUTS, so the self-write rail defends them like the policy file; and the store is found in the
// policy directory the Python services name where that is set, and beside the overlay where it is not.
func TestTheStoreIsFoundInThePolicyDirAndItsFilesAreDefended(t *testing.T) {
	p, root := loadStore(t, plugintest.Google())
	for _, file := range []string{"spec.json", "tools.json", "settings.json"} {
		if !slices.Contains(p.Sources, plugintest.Path(root, "google-workspace", file)) {
			t.Errorf("%s is not among the files this policy defends", file)
		}
	}
	if !slices.Contains(p.Sources, plugintest.Dir(root)) {
		t.Error("the store's directory is not among the roots this policy defends")
	}

	overlay := filepath.Join(t.TempDir(), "policy-overlay.json")
	t.Setenv("OPENASSIST_POLICY_OVERLAY", overlay)
	t.Setenv("OPENASSIST_POLICY_DIR", "")
	if got, want := PluginsDir(), filepath.Join(filepath.Dir(overlay), "plugins"); got != want {
		t.Errorf("with no policy dir named the store is at %s, want beside the overlay at %s", got, want)
	}
	named := t.TempDir()
	t.Setenv("OPENASSIST_POLICY_DIR", named)
	if got, want := PluginsDir(), filepath.Join(named, "plugins"); got != want {
		t.Errorf("with the policy dir named the store is at %s, want %s", got, want)
	}
}

// EACH WAY A PLUGIN IS OFF HAS A CODE, one word that stays the same when the sentence is reworded, so the console's row can say
// "waiting for a reload" or "a host the machine does not admit" without matching prose.
func TestEachWayAPluginIsOffHasACode(t *testing.T) {
	settings := func(edit func(string) string) func(root string) {
		return func(root string) {
			body := plugintest.Body(plugintest.ReadFile(t, root, "widgets", "settings.json"))
			plugintest.Tamper(t, root, "widgets", "settings.json", plugintest.SealText(edit(body)))
		}
	}
	for name, tc := range map[string]struct {
		damage func(root string)
		code   string
	}{
		"a file gone":                {func(root string) { _ = os.Remove(plugintest.Path(root, "widgets", "tools.json")) }, "files_not_whole"},
		"a spec edited off its hash": {func(root string) { plugintest.Tamper(t, root, "widgets", "spec.json", []byte("{}")) }, "files_not_whole"},
		"a tool without a direction": {func(root string) {
			plugintest.Tamper(t, root, "widgets", "spec.json", plugintest.Seal(widgetsSpecWithout("get_me")))
		}, "spec_refused"},
		"a host the machine refuses": {func(root string) {
			plugintest.Tamper(t, root, "widgets", "spec.json", plugintest.Seal(widgetsSpec("api.other.example")))
		}, "host_not_admitted"},
		"an extra settings key":        {settings(func(s string) string { return strings.Replace(s, `"files":`, `"owner":"me","files":`, 1) }), "settings_refused"},
		"a posture that is none":       {settings(func(s string) string { return strings.Replace(s, `"allow"`, `"sometimes"`, 1) }), "settings_refused"},
		"settings for another install": {settings(func(s string) string { return strings.Replace(s, `"spec":"`, `"spec":"0`, 1) }), "reload_pending"},
	} {
		root := copiedStore(t)
		tc.damage(root)
		p := &Policy{EgressAllowlist: []string{"api.widgets.example"}}
		if err := p.LoadPlugins(plugintest.Dir(root)); err != nil {
			t.Fatal(err)
		}
		health := p.PluginHealth()
		if len(health) != 1 || health[0].On || health[0].Code != tc.code || health[0].Reason == "" {
			t.Errorf("%s: the plugin reads %+v, want off with the code %s and a reason", name, health, tc.code)
		}
	}
}

// widgetsSpecWithout is the golden plugin's spec with no direction for one of its tools.
func widgetsSpecWithout(tool string) map[string]any {
	spec := widgetsSpec("api.widgets.example")
	delete(spec["directions"].(map[string]string), tool)
	return spec
}
