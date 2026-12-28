package server

import (
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"

	v1 "openassist/gateway/api/v1"
	"openassist/gateway/internal/audit"
	"openassist/gateway/internal/plugintest"
	"openassist/gateway/internal/policy"
)

// /healthz LISTS EACH PLUGIN OF THE STORE AS ON OR OFF HERE, WITH WHY, TO A CALLER HOLDING THE BEARER. The console lists a plugin as
// installed from the files it wrote, and a plugin can be off at this gateway while those files are all there: a host the machine does
// not admit, a settings file that is off its hash. Nothing else lets the console learn it. The names and reasons describe the machine,
// so an unauthenticated liveness probe is told none of them.
func TestHealthzSaysWhichPluginsAreOffHereAndWhyToABearerOnly(t *testing.T) {
	dir := t.TempDir()
	t.Setenv("OPENASSIST_DATA_DIR", dir)
	t.Setenv("OPENASSIST_BRAINS_DIR", filepath.Join(dir, "brains"))
	policyDir := t.TempDir()
	google, files := plugintest.Google(), plugintest.Files()
	google.Install(t, policyDir)
	files.Install(t, policyDir)
	pol := &policy.Policy{Version: 7, SHA256: "deadbeef", EgressAllowlist: []string{"gmail.googleapis.com"},
		Namespaces: map[string]policy.NamespacePolicy{"work": {}}}
	if err := pol.LoadPlugins(plugintest.Dir(policyDir)); err != nil { // google reaches www.googleapis.com too, which the list lacks
		t.Fatalf("loading the plugin store: %v", err)
	}

	auditor, err := audit.NewAuditor(filepath.Join(dir, "audit"), testAuditLimits)
	if err != nil {
		t.Fatalf("opening the audit log: %v", err)
	}
	t.Cleanup(func() { auditor.Close() })
	srv := newServer(Options{PolicyPath: filepath.Join(dir, "policy.json"), Policy: pol, Auditor: auditor})
	srv.token = "the-bearer"
	srv.tokenFile = filepath.Join(dir, "token")
	if err := os.WriteFile(srv.tokenFile, []byte("the-bearer"), 0o600); err != nil {
		t.Fatal(err)
	}
	ask := func(bearer string) string {
		r := httptest.NewRequest(http.MethodGet, "/healthz", nil)
		if bearer != "" {
			r.Header.Set("Authorization", "Bearer "+bearer)
		}
		w := httptest.NewRecorder()
		srv.routes().ServeHTTP(w, r)
		if w.Code != http.StatusOK {
			t.Fatalf("/healthz answered %d", w.Code)
		}
		return w.Body.String()
	}

	for _, leaked := range []string{"google-workspace", "filesystem", "egress_allowlist", "plugins"} {
		if body := ask(""); strings.Contains(body, leaked) {
			t.Errorf("an unauthenticated probe was told %q: %s", leaked, body)
		}
	}
	var got v1.HealthResponse
	if err := json.Unmarshal([]byte(ask("the-bearer")), &got); err != nil {
		t.Fatal(err)
	}
	byName := map[string]v1.PluginHealth{}
	for _, plugin := range got.Plugins {
		byName[plugin.Name] = plugin
	}
	if len(byName) != 2 {
		t.Fatalf("the bearer was told of %d plugins, want 2: %+v", len(byName), got.Plugins)
	}
	if off := byName["google-workspace"]; off.On || !strings.Contains(off.Reason, "www.googleapis.com") || off.SettingsSHA256 != "" ||
		off.Code != "host_not_admitted" {
		t.Errorf("the plugin whose host is not admitted reads %+v, want off, the host named, code host_not_admitted and no settings read", off)
	}
	if on := byName["filesystem"]; !on.On || on.Reason != "" || on.Code != "" || len(on.SettingsSHA256) != 64 {
		t.Errorf("the plugin that loaded whole reads %+v, want on with the hash of its settings and no code", on)
	}

	// The code tells the kinds apart whatever the sentence says: a settings file off its hash, and a new install the sentinel has not
	// reloaded, are different things for the console to show.
	codeOfFilesystem := func() string {
		got = v1.HealthResponse{}
		_ = json.Unmarshal([]byte(ask("the-bearer")), &got)
		for _, plugin := range got.Plugins {
			if plugin.Name == "filesystem" && !plugin.On {
				return plugin.Code + "|" + plugin.Reason
			}
		}
		return "on"
	}
	plugintest.Tamper(t, policyDir, "filesystem", "settings.json", []byte(`{"body":{},"sha256":"0"}`))
	if got := codeOfFilesystem(); !strings.HasPrefix(got, "files_not_whole|") || !strings.Contains(got, "settings.json") {
		t.Errorf("a plugin whose settings went off their hash reads %q, want files_not_whole and the file named", got)
	}
	later := plugintest.Files()
	later.Tools = later.Tools[:2]
	later.Install(t, policyDir)
	if got := codeOfFilesystem(); !strings.HasPrefix(got, "reload_pending|") {
		t.Errorf("a plugin installed over since the load reads %q, want reload_pending", got)
	}
}
