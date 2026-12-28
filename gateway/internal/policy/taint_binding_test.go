package policy

import (
	"testing"
	"time"
)

// A TRACE'S CHAT BINDING LIVES AS LONG AS THE TRACE IS BEING USED, not for TaskGrantTTL after it was stated. A child or a resumed run can go on past the 25 hours with
// no re-mint (the capability is not asked again), and the binding it lost meant its chat's posture (rule 8, the memory rule, the print store's key) fell back to the trace's own
// entries. Every read of a binding moves its time on; only a trace nothing has asked about for TaskGrantTTL is dropped, and only when another binding is made.
func TestABindingStaysForAsLongAsItsTraceIsAskedAbout(t *testing.T) {
	uses := map[string]func(trace string){
		"its session":                 func(trace string) { SessionOfTrace(trace) },
		"its session's posture":       func(trace string) { SessionPostureOf(trace) },
		"the chat's reads":            func(trace string) { chatReadSources(trace) },
		"the plugins it may carry":    func(trace string) { pluginsRead(trace) },
		"its read prints":             func(trace string) { readSnapshotOf(trace) },
		"what the owner typed":        func(trace string) { ownerSaid(trace, "hello there") },
		"what a plugin answered":      func(trace string) { pluginSaid(trace, "mail", "hello") },
		"whether its run began clean": func(trace string) { NoteRunBegun(trace) },
	}
	for name, use := range uses {
		t.Run(name, func(t *testing.T) {
			freshTaintScope(t)
			start := time.Now()
			withClock(t, func() time.Time { return start })
			BindTraceSession("long-run", "chat-1")
			BindTraceSession("idle-run", "chat-1")

			// Twenty hours in, only the long run is asked about.
			withClock(t, func() time.Time { return start.Add(20 * time.Hour) })
			use("long-run")

			// Thirty hours in a later turn is bound, which is when old bindings go: the idle one has been left for 30 hours, the long run for 10.
			withClock(t, func() time.Time { return start.Add(30 * time.Hour) })
			BindTraceSession("next-turn", "chat-1")
			if got := SessionOfTrace("long-run"); got != "chat-1" {
				t.Errorf("a run that was asked about 10 hours ago lost its chat (%q) because it was bound 30 hours ago", got)
			}
			if got := SessionOfTrace("idle-run"); got != "" {
				t.Errorf("a run nothing has asked about for 30 hours kept its chat (%q): the map is bounded by the traces used within the window", got)
			}
		})
	}
}

// THE LOST BINDING IS WHAT THE REFRESH PREVENTS: a run that read a page in its chat and then went on past TaskGrantTTL is still in that chat when it writes.
func TestARunPastTheBindingWindowStillAsksForItsChatsEarlierReads(t *testing.T) {
	dir := freshTaintScope(t)
	p := taintPolicy()
	start := time.Now()
	withClock(t, func() time.Time { return start })
	BindTraceSession("turn-1", "chat-1")
	chatRead(t, p, "turn-1", "web_fetch", map[string]any{"url": "https://pypi.org/simple/"})
	BindTraceSession("child-1", "chat-1")

	// The child goes on for two days, with a call every ten hours, and the capability is never minted again; other chats' turns are bound in between.
	for hours := 10; hours <= 48; hours += 10 {
		at := start.Add(time.Duration(hours) * time.Hour)
		withClock(t, func() time.Time { return at })
		BindTraceSession("elsewhere-"+time.Duration(hours).String(), "chat-2")
		if asked := chatWriteAsks(t, p, dir, "child-1", "w"+time.Duration(hours).String()); asked.Rule != RuleTaintedTurnAsks {
			t.Fatalf("the child's write %d hours in answered %s/%s, want %s: it lost its chat's posture", hours, asked.Decision, asked.Rule, RuleTaintedTurnAsks)
		}
	}
}
