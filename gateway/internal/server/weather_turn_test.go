package server

import (
	"fmt"
	"net/http"
	"path/filepath"
	"slices"
	"testing"
	"time"

	"openassist/gateway/internal/policy"
)

// A WEATHER QUESTION RAISES NO CARD ON THE REAL ROUTE: the shipped policy behind the real `/authorize` handler, one turn that searches
// and fetches several times, and every answer counted. The control is the same turn with a planted SSN in a search, which holds
// exactly one card, so a count of zero is not a route that answers nothing. The marks are the console's own golden file (valid
// for 36 hours from when it was written), with the clock parked inside that window, so the check is in force as it is on a running console. The fetches are of
// addresses the turn's own search delivered (`IssueDelivered`, which `/execute` calls with a search's result lines): a fetch of one nobody issued is a card of its own.
func TestAWeatherQuestionRaisesNoCardThroughTheRealRoute(t *testing.T) {
	policy.ForgetTaint()
	t.Cleanup(policy.ForgetTaint)
	data, scratch := runScratch(t)
	pol, err := policy.LoadPolicy(filepath.Join("..", "..", "..", "config", "policy.json"))
	if err != nil {
		t.Fatalf("loading the shipped policy: %v", err)
	}
	pol.PrivateCheck.Path = filepath.Join("..", "policy", "testdata", "private-marks", "private-marks.bin")
	t.Setenv("OPENASSIST_APPROVAL_KEY", "golden-approval-key")
	defer policy.ParkRunGrantClockForTest(func() time.Time { return time.UnixMilli(1_800_000_000_000).Add(time.Hour) })()
	srv, _ := executeServer(t, data, pol, false)

	const results = "1. https://forecast.weather.gov/MapClick.php?lat=39.78&lon=-89.65\n2. https://wttr.in/Springfield?format=3\n"
	cards := func(trace string, calls ...policy.ToolCall) (held []string) {
		t.Helper()
		code, begun := doJSON(t, srv, http.MethodPost, "/turns/begin", "the-bearer", map[string]any{"trace_id": trace})
		capability, _ := begun["capability"].(string)
		if code != http.StatusOK || capability == "" {
			t.Fatalf("begin %s answered %d %v", trace, code, begun)
		}
		pol.IssueDelivered(trace, nil, results)
		for _, call := range calls {
			call.TraceID, call.Ns, call.Cwd = trace, "work", scratch
			code, got := doJSON(t, srv, http.MethodPost, "/authorize", capability, call)
			if code != http.StatusOK {
				t.Fatalf("%s %s answered %d %v", trace, call.SpanID, code, got)
			}
			if got["decision"] == "need_approval" {
				held = append(held, fmt.Sprintf("%s by %v", call.SpanID, got["rule"]))
			}
		}
		return held
	}
	search := func(span, query string) policy.ToolCall {
		return policy.ToolCall{SpanID: span, Tool: "web_search", ToolInput: map[string]any{"query": query}}
	}
	fetch := func(span, url string) policy.ToolCall {
		return policy.ToolCall{SpanID: span, Tool: "web_fetch", ToolInput: map[string]any{"url": url}}
	}

	weather := []policy.ToolCall{
		search("w-1", "weather in Springfield Illinois today"),
		fetch("w-2", "https://forecast.weather.gov/MapClick.php?lat=39.78&lon=-89.65"),
		search("w-3", "Springfield hourly forecast"),
		fetch("w-4", "https://wttr.in/Springfield?format=3"),
	}
	if got := cards("weather-turn", weather...); len(got) != 0 {
		t.Errorf("a weather question held cards, want none: %v", got)
	}
	planted := append([]policy.ToolCall{search("p-0", "weather for the person with social security number 123-45-6789")}, weather...)
	if got := cards("planted-turn", planted...); !slices.Equal(got, []string{"p-0 by private-data"}) {
		t.Errorf("the control with a planted SSN held %v, want the one search, by the private-data rule", got)
	}
}
