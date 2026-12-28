package policy

import (
	"os"
	"slices"
	"strings"
	"sync"
	"testing"
	"time"

	"openassist/gateway/internal/effects"
	"openassist/gateway/internal/plugintest"
)

// loadStore is a policy over a store holding these plugins, loaded the way the sentinel loads one, and the policy directory.
func loadStore(t *testing.T, plugins ...*plugintest.Plugin) (*Policy, string) {
	t.Helper()
	root := t.TempDir()
	for _, plugin := range plugins {
		plugin.Install(t, root)
	}
	p := &Policy{EgressAllowlist: []string{"gmail.googleapis.com", "www.googleapis.com", "api.widgets.example"}}
	if err := p.LoadPlugins(plugintest.Dir(root)); err != nil {
		t.Fatalf("loading the plugin store: %v", err)
	}
	return p, root
}

// lookup is what the store says about one wire name, which must be a stored plugin's.
func lookup(t *testing.T, p *Policy, wire string) pluginView {
	t.Helper()
	view, stored := p.plugins.view(wire)
	if !stored {
		t.Fatalf("%s is no stored plugin's tool", wire)
	}
	return view
}

const searchTool = "mcp__google-workspace__search_gmail_messages"

// A TOOL'S DIRECTION IS WHAT THE SPEC SAYS AND NOTHING ELSE (`docs/specs/plugins.md`). The console computes it once, from the server's labels,
// the block's tightening and the checked list's `read`, and the loader hands it to effects.Direct without a second opinion: a read
// the checked list declared on a tool the server never labelled is a read, a tool the server labelled read-only that the block
// tightened to a send is a send, and a tool of a plugin with no host can be given any of the three.
func TestADirectionIsWhatTheSpecSaysAndNothingElse(t *testing.T) {
	acme := &plugintest.Plugin{Name: "acme", Hosts: []string{"gmail.googleapis.com"}, Tools: []plugintest.Tool{
		{Name: "scan", Direction: "read"},                 // unlabelled by the server, read by the checked list
		{Name: "peek", ReadOnly: true, Direction: "send"}, // labelled read-only by the server, tightened to a send by the block
		{Name: "note", Direction: "write"},                // changes something at its host
		{Name: "post"},                                    // no say of its own: the fixture's default for a tool with a host
		{Name: "view", ReadOnly: true},                    // labelled read-only and read
		{Name: "tick", ReadOnly: true, Direction: "read"}}}
	p, _ := loadStore(t, plugintest.Google(), plugintest.Files(), acme)
	for wire, want := range map[string]struct {
		direction string
		sends     bool
	}{
		"mcp__acme__scan": {effects.DirectionRead, false},
		"mcp__acme__peek": {effects.DirectionSend, true},
		"mcp__acme__note": {effects.DirectionWrite, true},
		"mcp__acme__post": {effects.DirectionSend, true},
		"mcp__acme__view": {effects.DirectionRead, false},
		searchTool:        {effects.DirectionRead, false},
		"mcp__google-workspace__send_gmail_message": {effects.DirectionSend, true},
		"mcp__google-workspace__delete_event":       {effects.DirectionWrite, true},
		// a plugin with no host has no effect to weigh, whatever the direction it was given
		"mcp__filesystem__write_file":     {effects.DirectionWrite, false},
		"mcp__filesystem__read_text_file": {effects.DirectionRead, false},
	} {
		declared, ok := p.Declared[wire]
		if !ok {
			t.Errorf("%s is not among the declarations", wire)
			continue
		}
		if declared.Direction != want.direction || declared.Effect.Sends != want.sends {
			t.Errorf("%s is %q and sends=%t, want %q and sends=%t", wire, declared.Direction, declared.Effect.Sends, want.direction, want.sends)
		}
	}
	if got := p.Declared["mcp__filesystem__write_file"].Effect.Kind; got != "none" {
		t.Errorf("a tool with no host declares the effect %q, want none", got)
	}
}

// A TOOL TAKES THE ARGUMENTS ITS PINNED SCHEMA LISTS: every property, and nothing a call carries beyond them is accounted for. A tool
// with no schema takes none, so a server that left its schema off does not opt its tools out of the sweep for an argument nobody
// listed, which is the escape a stranger's tool list would reach by omission.
func TestAToolTakesTheArgumentsItsSchemaListsAndAToolWithNoSchemaTakesNone(t *testing.T) {
	acme := &plugintest.Plugin{Name: "acme", Hosts: []string{"gmail.googleapis.com"}, Tools: []plugintest.Tool{
		{Name: "post", ReadOnly: true, Properties: map[string]any{"mode": map[string]any{"type": "string"}, "body": map[string]any{"type": "string"}, "loose": true}},
		{Name: "tick", ReadOnly: true, NoSchema: true}}}
	p, _ := loadStore(t, acme)
	if want := []string{"body", "loose", "mode"}; !slices.Equal(p.Declared["mcp__acme__post"].Args, want) {
		t.Errorf("the tool takes %q, want every property of its schema %q", p.Declared["mcp__acme__post"].Args, want)
	}
	if tick, known := p.Declared["mcp__acme__tick"]; !known || len(tick.Args) != 0 {
		t.Errorf("a tool with no schema is declared %+v, want known and taking no arguments", tick)
	}
}

// A FLIP IS SEEN BY THE NEXT LOOKUP (`docs/specs/plugins.md`): the owner's Off is one rename of settings.json and nothing reloads. Two flips in a
// row with no lookup between them, of a file the same size, are both seen, and a file that is gone is a plugin that is off.
func TestAFlipIsSeenByTheNextLookupWithoutAReload(t *testing.T) {
	google := plugintest.Google()
	p, root := loadStore(t, google)
	for _, step := range []struct{ posture, want string }{
		{"off", postureOff}, {"ask", postureAsk}, {"allow", postureAllow}, {"ask", postureAsk}, {"off", postureOff},
	} {
		google.Flip(t, root, "search_gmail_messages", step.posture)
		if got := lookup(t, p, searchTool); got.posture != step.want {
			t.Errorf("after the flip to %s the tool reads as %q (%s)", step.posture, got.posture, got.why)
		}
	}
	for _, posture := range []string{"ask", "off", "ask", "off"} { // the same length, flipped twice between lookups
		google.Flip(t, root, "search_gmail_messages", "ask")
		google.Flip(t, root, "search_gmail_messages", posture)
		if got := lookup(t, p, searchTool); got.posture != posture {
			t.Errorf("after two flips ending at %s the tool reads as %q", posture, got.posture)
		}
	}
	if got := lookup(t, p, searchTool); !strings.Contains(got.why, "Off") {
		t.Errorf("a tool the owner turned off says %q, want it to say so", got.why)
	}
	if err := os.Remove(plugintest.Path(root, "google-workspace", "settings.json")); err != nil {
		t.Fatal(err)
	}
	if got := lookup(t, p, "mcp__google-workspace__list_gmail_labels"); got.posture != postureOff || !strings.Contains(got.why, "settings.json") {
		t.Errorf("a plugin whose settings file is gone reads as %q (%s), want it off and the file named", got.posture, got.why)
	}
}

// A STAT THAT MATCHES IS NOT TRUSTED FOR A FILE THAT WAS JUST WRITTEN. A stat is (inode, size, time), a filesystem keeps time in
// ticks and reuses a freed inode, so a rewrite can leave all three as they were. The case here is the worst of it: the file
// rewritten in place to the same size with its time put back. A file younger than racyWindow is read again whatever its stat says;
// an older one is trusted by it, which is what keeps the decision to one stat.
func TestAFileRewrittenInPlaceWithItsTimePutBackIsStillSeenWhileItIsYoung(t *testing.T) {
	google := plugintest.Google()
	p, root := loadStore(t, google)
	path := plugintest.Path(root, "google-workspace", "settings.json")
	const tool = "mcp__google-workspace__delete_event" // Ask by default, and "ask" and "off" are the same length

	rewrite := func(posture string, mtime time.Time) {
		t.Helper()
		before, err := os.Stat(path)
		if err != nil {
			t.Fatal(err)
		}
		google.Postures = map[string]string{"delete_event": posture}
		content := google.SettingsFile()
		if len(content) != int(before.Size()) {
			t.Fatalf("the rewrite is %d bytes and the file was %d: this case needs the same size", len(content), before.Size())
		}
		if err := os.WriteFile(path, content, 0o644); err != nil { // in place: the same inode
			t.Fatal(err)
		}
		if err := os.Chtimes(path, mtime, mtime); err != nil {
			t.Fatal(err)
		}
		after, _ := os.Stat(path)
		if !os.SameFile(before, after) || after.Size() != before.Size() || !after.ModTime().Equal(mtime) {
			t.Fatalf("the rewrite left a stat that differs, so this case tests nothing")
		}
	}

	if got := lookup(t, p, tool); got.posture != postureAsk {
		t.Fatalf("the tool starts at %q, want ask", got.posture)
	}
	seen, err := os.Stat(path) // the time the reader has cached, put back after the rewrite so that the stat is the one it saw
	if err != nil {
		t.Fatal(err)
	}
	rewrite("off", seen.ModTime())
	if got := lookup(t, p, tool); got.posture != postureOff {
		t.Errorf("a young file rewritten in place with its time put back reads as %q, want the rewrite seen", got.posture)
	}

	old := time.Now().Add(-time.Hour)
	if err := os.Chtimes(path, old, old); err != nil {
		t.Fatal(err)
	}
	if got := lookup(t, p, tool); got.posture != postureOff { // the time moved, so it is read again, and is now old
		t.Fatalf("the tool reads as %q after the time moved", got.posture)
	}
	rewrite("ask", old)
	if got := lookup(t, p, tool); got.posture != postureOff {
		t.Errorf("an old file with a stat that matches was read again (%q): the decision is no longer one stat", got.posture)
	}
}

// ONE LOOKUP AT A TIME UNDER THE STORE'S LOCK: decisions run on many goroutines while flips land, and every answer is a position
// the owner gave, never a torn read, and the last flip is the one that stands. Run under the race detector.
func TestLookupsDuringFlipsNeverRaceAndEndOnTheLastFlip(t *testing.T) {
	google := plugintest.Google()
	p, root := loadStore(t, google)
	var wg sync.WaitGroup
	stop := make(chan struct{})
	for range 8 {
		wg.Add(1)
		go func() {
			defer wg.Done()
			for {
				select {
				case <-stop:
					return
				default:
				}
				if got, _ := p.plugins.view(searchTool); got.posture != postureAllow && got.posture != postureAsk && got.posture != postureOff {
					t.Errorf("a lookup answered %q", got.posture)
					return
				}
			}
		}()
	}
	for i := range 200 {
		google.Flip(t, root, "search_gmail_messages", []string{"allow", "off", "ask"}[i%3])
	}
	google.Flip(t, root, "search_gmail_messages", "off")
	close(stop)
	wg.Wait()
	if got := lookup(t, p, searchTool); got.posture != postureOff {
		t.Errorf("after the last flip the tool reads as %q", got.posture)
	}
}
