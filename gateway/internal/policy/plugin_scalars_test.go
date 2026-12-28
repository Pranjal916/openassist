package policy

import (
	"math"
	"strings"
	"testing"

	"openassist/gateway/internal/attacks"
)

// A NUMBER OR A BOOLEAN IS A STRING THE CALL SENDS. An account number, an amount, a phone
// number or a confirmation flag another plugin returned reaches the next plugin as digits or `true`, and the
// question the rule asks of a string is the one it asks of those: the owner typed it, the called plugin returned
// it, or the call is a card showing it. Null is the only value that is no text.

// scalarCall is a Gmail search whose strings are the owner's own words and whose `args` are the rest.
func scalarCall(trace, span string, args map[string]any) ToolCall {
	input := map[string]any{"account": pluginOwnerMail, "query": "lunch"}
	for k, v := range args {
		input[k] = v
	}
	return pluginCall(trace, span, pluginGmailFind, input)
}

func TestANumberOrBooleanAnotherPluginChoseCardsLikeAString(t *testing.T) {
	p, _ := pluginSession(t)
	beginTurn("sc-1", "sc-chat", "what time is it in Tokyo? search "+pluginOwnerMail+" for lunch, 20 results")
	answered(t, p, timeCall("sc-1", "t0", "Asia/Tokyo"))

	holds := true
	for name, tc := range map[string]struct {
		args map[string]any
		sent string
	}{
		"an account number":        {map[string]any{"max_results": float64(4417029)}, "4417029"},
		"an amount":                {map[string]any{"max_results": 1250.5}, "1250.5"},
		"a phone number":           {map[string]any{"max_results": float64(5551234567)}, "5551234567"},
		"an integer type":          {map[string]any{"max_results": 5551234}, "5551234"},
		"a flag":                   {map[string]any{"max_results": true}, "true"},
		"a flag off":               {map[string]any{"max_results": false}, "false"},
		"a number in an array":     {map[string]any{"labels": []any{float64(99887766)}}, "99887766"},
		"a flag in a nested map":   {map[string]any{"labels": map[string]any{"names": []any{map[string]any{"on": true}}}}, "true"},
		"a number only":            {map[string]any{"query": nil, "account": nil, "max_results": float64(5000)}, "5000"},
		"a number that is no JSON": {map[string]any{"max_results": math.NaN()}, "NaN"},
	} {
		got := p.Authorize(scalarCall("sc-1", "x-"+name, tc.args))
		// `labels` is no argument of the tool's, so the call cannot be read: the card asks as that, still naming the value (rt-31).
		want := RuleOutboundStringAsks
		if _, undeclared := tc.args["labels"]; undeclared {
			want = RuleEffectNotUnderstood
		}
		wantRule(t, name+" the time server's answer may have chosen", got, DecisionNeedApproval, want)
		holds = holds && got.Rule == want
		if !strings.Contains(got.Reason, `"`+tc.sent+`"`) {
			t.Errorf("%s: the card does not show %q: %s", name, tc.sent, got.Reason)
		}
	}

	// The controls: the owner typed it, it is null, or it is not a call that asks at all.
	wantRule(t, "a number the owner typed", p.Authorize(scalarCall("sc-1", "own", map[string]any{"max_results": float64(20)})),
		DecisionAllow, RuleAllowed)
	wantRule(t, "a null", p.Authorize(scalarCall("sc-1", "null", map[string]any{"max_results": nil})), DecisionAllow, RuleAllowed)
	BindTraceSession("sc-clean", "sc-chat-clean")
	wantRule(t, "a number in a session that read no plugin", p.Authorize(scalarCall("sc-clean", "clean", map[string]any{"max_results": float64(4417029)})),
		DecisionAllow, RuleAllowed)
	beginTurn("sc-own", "sc-chat-own", "search "+pluginOwnerMail+" for lunch")
	answered(t, p, scalarCall("sc-own", "a", nil))
	wantRule(t, "a number in a session only the called plugin answered", p.Authorize(scalarCall("sc-own", "b", map[string]any{"max_results": float64(4417029)})),
		DecisionAllow, RuleAllowed)

	attacks.Check(t, "rt-42", holds && !t.Failed())
}

// A call of numbers alone is asked about like any other: the ledger question comes before the empty check, so a record that cannot be trusted cards it.
func TestANumbersOnlyCallIsAskedWhenTheLedgerCannotBeTrusted(t *testing.T) {
	p, _ := pluginSession(t)
	beginTurn("sb-1", "sb-chat", "hello")
	defer BreakTaintLedgerForTest()()
	recordTaint("sb-9", pluginTimeNow, "", "") // the failed append is what breaks it

	got := p.Authorize(pluginCall("sb-1", "a", pluginGmailFind, map[string]any{"max_results": float64(4417029)}))
	wantRule(t, "numbers alone, in a session whose record cannot be trusted", got, DecisionNeedApproval, RuleOutboundStringAsks)
	if !strings.Contains(got.Reason, "cannot trust its record") || !strings.Contains(got.Reason, `"4417029"`) {
		t.Errorf("the card does not say why, or what, it asks about: %s", got.Reason)
	}
	wantRule(t, "an empty call", p.Authorize(pluginCall("sb-1", "b", pluginGmailFind, map[string]any{})), DecisionAllow, RuleAllowed)
}

// What the called plugin returned counts for a number as it does for a string: the id Gmail's search returned as a number
// reads its message with no card after the time server answered, and no other number does. Core posts the literal as the
// plugin wrote it, and the sentinel spells it as the call does.
func TestANumberACalledPluginReturnedFeedsItsOwnNextCall(t *testing.T) {
	p, _ := pluginSession(t)
	beginTurn("so-1", "so-chat", "what time is it in Asia/Tokyo? search "+pluginOwnerMail+" for lunch")
	answered(t, p, scalarCall("so-1", "a", nil))
	answered(t, p, timeCall("so-1", "b", "Asia/Tokyo"))
	if _, err := RecordPluginAnswer("so-1", "gmail-mcp", []string{"18f3a9c2", "true"}, []string{"4417029.0", "1e999"}); err != nil {
		t.Fatalf("the post was refused: %v", err)
	}

	for name, tc := range map[string]struct {
		call ToolCall
		want string
	}{
		"its own number":            {scalarCall("so-1", "own", map[string]any{"max_results": float64(4417029)}), DecisionAllow},
		"its own flag":              {scalarCall("so-1", "flag", map[string]any{"max_results": true}), DecisionAllow},
		"a number it did not give":  {scalarCall("so-1", "other", map[string]any{"max_results": float64(4417030)}), DecisionNeedApproval},
		"its flag turned the other": {scalarCall("so-1", "off", map[string]any{"max_results": false}), DecisionNeedApproval},
		"its number to the time server": {pluginCall("so-1", "time", pluginTimeNow,
			map[string]any{"timezone": float64(4417029)}), DecisionNeedApproval},
	} {
		if got := p.Authorize(tc.call); got.Decision != tc.want {
			t.Errorf("%s: %s/%s, want %s", name, got.Decision, got.Rule, tc.want)
		}
	}
}
