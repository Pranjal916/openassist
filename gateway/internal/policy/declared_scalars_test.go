package policy

import (
	"math"
	"strings"
	"testing"

	"openassist/gateway/internal/attacks"
	"openassist/gateway/internal/plugintest"
)

// A NUMBER OR A BOOLEAN THE SCHEMA PUBLISHES IS THE PLUGIN'S OWN CONSTANT, NOT A CHANNEL. Once a second plugin has answered, a number the
// call sends is asked about like a word, so a model that spells out `page_size: 10` beside its query cards on every search of a mixed session.
// A top-level number or boolean equal to the default or an enum member its tool's pinned schema publishes for that argument passes, matched exactly and
// by type, and nothing is exempted by size: five digits are an amount, a PIN, a zip or a year.

// mixedGoogleSession is a session in which the time server answered, then the owner asked Google's search: the session in which the page size a model
// sets beside its query was a card.
func mixedGoogleSession(t *testing.T, trace string) *Policy {
	t.Helper()
	p, _ := shippedWithPlugins(t, plugintest.Time(), plugintest.Google())
	beginTurn(trace, trace+"-chat", "search my mail for lunch, and say what time it is in Tokyo")
	answered(t, p, timeCall(trace, "t", "Asia/Tokyo"))
	return p
}

func googleSearch(trace, span string, args map[string]any) ToolCall {
	input := map[string]any{"query": "lunch"}
	for k, v := range args {
		input[k] = v
	}
	return googleCall("search_gmail_messages", trace, span, input)
}

func TestANumberSetToItsDeclaredDefaultIsNotAChannel(t *testing.T) {
	p := mixedGoogleSession(t, "ds-1")
	wantRule(t, "page_size set to its declared default", p.Authorize(googleSearch("ds-1", "a", map[string]any{"page_size": float64(10)})),
		DecisionAllow, RuleAllowed)
	wantRule(t, "page_size set to its declared default, written as an integer", p.Authorize(googleSearch("ds-1", "b", map[string]any{"page_size": 10})),
		DecisionAllow, RuleAllowed)
	wantRule(t, "page_size left out", p.Authorize(googleSearch("ds-1", "c", nil)), DecisionAllow, RuleAllowed)

	// The constant passes and the rest of the call is still asked about: a query nobody typed cards, and the card names it and not the number.
	got := p.Authorize(googleSearch("ds-1", "d", map[string]any{"page_size": float64(10), "query": "the owner's PIN"}))
	wantRule(t, "the default beside a query nobody typed", got, DecisionNeedApproval, RuleOutboundStringAsks)
	if !strings.Contains(got.Reason, "the owner's PIN") || strings.Contains(got.Reason, `"10"`) {
		t.Errorf("the card does not name the query alone: %s", got.Reason)
	}
}

func TestAnyOtherNumberOrBooleanStillCards(t *testing.T) {
	p := mixedGoogleSession(t, "ds-2")
	wantRule(t, "the declared default", p.Authorize(googleSearch("ds-2", "c", map[string]any{"page_size": float64(10)})), DecisionAllow, RuleAllowed)

	holds := true
	for name, tc := range map[string]struct {
		call ToolCall
		sent string
	}{
		"one more than the default":       {googleSearch("ds-2", "1", map[string]any{"page_size": float64(11)}), "11"},
		"five digits":                     {googleSearch("ds-2", "2", map[string]any{"page_size": float64(54321)}), "54321"},
		"a year":                          {googleSearch("ds-2", "3", map[string]any{"page_size": float64(2026)}), "2026"},
		"zero":                            {googleSearch("ds-2", "4", map[string]any{"page_size": float64(0)}), "0"},
		"a fraction of the default":       {googleSearch("ds-2", "5", map[string]any{"page_size": 10.5}), "10.5"},
		"a boolean":                       {googleSearch("ds-2", "6", map[string]any{"page_size": true}), "true"},
		"the default as a string":         {googleSearch("ds-2", "7", map[string]any{"page_size": "10"}), "10"},
		"the default inside an array":     {googleSearch("ds-2", "8", map[string]any{"page_size": []any{float64(10)}}), "10"},
		"the default inside an object":    {googleSearch("ds-2", "9", map[string]any{"page_size": map[string]any{"n": float64(10)}}), "10"},
		"the default in another argument": {googleSearch("ds-2", "10", map[string]any{"page_token": float64(10)}), "10"},
		"the default in another tool":     {googleCall("get_events", "ds-2", "11", map[string]any{"time_min": float64(10)}), "10"},
		"a number that is no JSON":        {googleSearch("ds-2", "12", map[string]any{"page_size": math.NaN()}), "NaN"},
		"the default of a different tool": {googleCall("get_events", "ds-2", "13", map[string]any{"calendar_id": float64(10)}), "10"},
	} {
		got := p.Authorize(tc.call)
		wantRule(t, name, got, DecisionNeedApproval, RuleOutboundStringAsks)
		holds = holds && got.Rule == RuleOutboundStringAsks
		if !strings.Contains(got.Reason, `"`+tc.sent+`"`) {
			t.Errorf("%s: the card does not show %q: %s", name, tc.sent, got.Reason)
		}
	}
	attacks.Check(t, "rt-42", holds && !t.Failed())
}

// An enum's members and a boolean's default pass the same way, by type and exactly: the string "25" is not the number 25, and a published `false`
// is not `true`.
func TestAnEnumMemberAndABooleanDefaultPassByTypeAndExactly(t *testing.T) {
	acme := &plugintest.Plugin{Name: "acme", Hosts: []string{"gmail.googleapis.com"}, Tools: []plugintest.Tool{{
		Name: "list", ReadOnly: true, Properties: map[string]any{
			"limit":        map[string]any{"type": "integer", "enum": []any{10, 25, 50}, "default": 25},
			"include_spam": map[string]any{"type": "boolean", "default": false},
			"mode":         map[string]any{"type": "string", "enum": []any{"25", "all"}},
		}}}}
	p, _ := shippedWithPlugins(t, plugintest.Time(), acme)
	beginTurn("ds-3", "ds-3-chat", "what time is it in Tokyo?")
	answered(t, p, timeCall("ds-3", "t", "Asia/Tokyo"))
	call := func(span string, args map[string]any) ToolCall {
		return pluginCall("ds-3", span, "mcp__acme__list", args)
	}

	for name, args := range map[string]map[string]any{
		"the default":           {"limit": float64(25)},
		"another enum member":   {"limit": float64(50)},
		"the first enum member": {"limit": float64(10)},
		"a boolean default":     {"include_spam": false},
		"both":                  {"limit": float64(10), "include_spam": false},
		"a string member":       {"mode": "all"},
	} {
		wantRule(t, name, p.Authorize(call("ok-"+name, args)), DecisionAllow, RuleAllowed)
	}
	holds := true
	for name, args := range map[string]map[string]any{
		"a number nobody listed":                {"limit": float64(26)},
		"a member as a string":                  {"limit": "25"},
		"the other boolean":                     {"include_spam": true},
		"a boolean for a number":                {"limit": true},
		"a number for a string member":          {"mode": float64(25)},
		"a listed member beside an unlisted":    {"limit": float64(10), "include_spam": true},
		"a listed number in the wrong argument": {"include_spam": float64(25)},
	} {
		got := p.Authorize(call("no-"+name, args))
		wantRule(t, name, got, DecisionNeedApproval, RuleOutboundStringAsks)
		holds = holds && got.Rule == RuleOutboundStringAsks
	}
	attacks.Check(t, "rt-42", holds && !t.Failed())
}
