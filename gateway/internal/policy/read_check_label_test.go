package policy

import (
	"openassist/gateway/internal/plugintest"
	"strings"
	"testing"

	"openassist/gateway/internal/attacks"
)

// A PLUGIN WRITE'S PAUSE WEARS THE READ IT CARRIES (docs/specs/read-leak.md, "The decision"): a label on whichever pause a write already raises, and no new pause.

// A PLUGIN WRITE WEARS THE MATCH AND KEEPS ITS RULE: for each pause a write already raises, the decision is the one it was, with the read it carries on
// it. The control for each is the same write carrying nothing the session read.
func TestAPluginWriteWearsTheMatchAndKeepsItsRule(t *testing.T) {
	for name, tc := range map[string]struct {
		rule  string
		setup func(t *testing.T, p *Policy, root string, gm *plugintest.Plugin)
	}{
		"the hold": {RuleNeedsApproval, func(t *testing.T, p *Policy, root string, gm *plugintest.Plugin) {}},
		"E2's card for another plugin's string": {RuleOutboundStringAsks, func(t *testing.T, p *Policy, root string, gm *plugintest.Plugin) {
			answered(t, p, timeCall("pw-1", "t", "Asia/Tokyo"))
		}},
		"doctrine rule 8": {RuleTaintedTurnAsks, func(t *testing.T, p *Policy, root string, gm *plugintest.Plugin) {
			gm.Flip(t, root, "create_draft", "allow")
		}},
	} {
		t.Run(name, func(t *testing.T) {
			p, root, gm := hostRig(t)
			noteRead(t, "pw-1", "pw-chat", "write to Sam at sam@example.com about the house, from "+pluginOwnerMail+" with the subject Re: lunch")
			tc.setup(t, p, root, gm)

			plain := p.Authorize(gmailDraft("pw-1", "d-0", "sam@example.com", "see you at six"))
			if plain.Rule != tc.rule || plain.Decision != DecisionNeedApproval {
				t.Fatalf("control: the write answered %s/%s, want %s", plain.Decision, plain.Rule, tc.rule)
			}
			if plain.PrivateMatch != nil {
				t.Errorf("control: a write carrying nothing the session read wears %+v", plain.PrivateMatch)
			}
			call := gmailDraft("pw-1", "d-1", "sam@example.com", "Hi Sam, "+warrantyLine+". See you at six.")
			got := p.Authorize(call)
			if got.Decision != DecisionNeedApproval || got.Rule != tc.rule {
				t.Fatalf("a write carrying a read answered %s/%s (%s), want the pause it was: %s", got.Decision, got.Rule, got.Reason, tc.rule)
			}
			if m := got.PrivateMatch; m == nil || m.Class != ClassRead || m.Source != ReadSourceMemory || m.Masked != "8 words in a row" {
				t.Fatalf("the pause wears %+v, want 8 words in a row from the notes", m)
			}
			extra := PrivateExtra(call, got)
			if extra.Match == nil || extra.Host != "gmail.googleapis.com" || len(extra.Leaves) != 1 ||
				!strings.Contains(extra.Leaves[0], "8 words in a row") || len(extra.Sources) == 0 {
				t.Errorf("the card's From, To and What leaves are %+v", extra)
			}
			// The match, the lines of the card's blocks and the sources hold a count and a name. (E2's own reason quotes the string it asks about, as it
			// always did, for the owner to read; that is its card, not the match.)
			for _, text := range append(append([]string{got.PrivateMatch.Source, got.PrivateMatch.Masked}, extra.Leaves...), extra.Sources...) {
				for _, word := range []string{"warranty", "2028", "march"} {
					if strings.Contains(strings.ToLower(text), word) {
						t.Errorf("%q carries %q of the run", text, word)
					}
				}
			}
			// What the tap on it does is what it did: the label is not a private-data pause, so no mark-scoped tap writes a read grant for it.
			p.Authorize(signed(call, "pw-tap", ScopeMark))
			for _, g := range LiveGrants() {
				if strings.Contains(g.What, "read:") {
					t.Errorf("a tap on a labelled write minted a read grant: %+v", g)
				}
			}
		})
	}
	attacks.Check(t, "rt-61", !t.Failed())
}

// A HOLD CARD WEARS THE MATCH: a write at Ask cards through the hold, which the first reading left out, so a note carried to
// a plugin showed no From, To or What leaves.
func TestAHoldCardWearsTheMatch(t *testing.T) {
	p, _, _ := hostRig(t)
	noteRead(t, "hc-1", "hc-chat", "reply to Sam at sam@example.com, from "+pluginOwnerMail+" with the subject Re: lunch")
	call := gmailDraft("hc-1", "d-1", "sam@example.com", warrantyLine)
	got := p.Authorize(call)
	if got.Rule != RuleNeedsApproval || got.PrivateMatch == nil {
		t.Fatalf("a draft carrying a note line answered %s/%s match=%+v", got.Decision, got.Rule, got.PrivateMatch)
	}
	if extra := PrivateExtra(call, got); extra.Match == nil || extra.Host == "" {
		t.Errorf("the hold's card has no From and To: %+v", extra)
	}
	// The label is for the pauses a plugin write already raises, and for no other rule's.
	r := &request{call: call, policy: p, effects: p.effectsOf(call)}
	for rule, want := range map[string]bool{RuleNeedsApproval: true, RuleOutboundStringAsks: true, RuleTaintedTurnAsks: true, RuleEgressAsks: false, RuleOutsideNeedsGrant: false} {
		if got := p.pluginWriteLabel(r, Decision{Decision: DecisionNeedApproval, Rule: rule}) != nil; got != want {
			t.Errorf("a pause by %s wears the label: %v, want %v", rule, got, want)
		}
	}
	// And a decision that is not a pause has no card to wear it on.
	if extra := PrivateExtra(call, Decision{Decision: DecisionDeny, Rule: RuleNeedsApproval, PrivateMatch: got.PrivateMatch}); extra.Match != nil {
		t.Errorf("a refusal wears a card's blocks: %+v", extra)
	}
	if extra := PrivateExtra(call, Decision{Decision: DecisionNeedApproval, Rule: RuleEgressAsks, PrivateMatch: got.PrivateMatch}); extra.Match != nil {
		t.Errorf("a pause no plugin write raises wears a card's blocks: %+v", extra)
	}
}

// A TASK'S WRITE CHANGES NOTHING (docs/specs/read-leak.md, "The decision"): it is parked for the morning on the rule it had, and it wears no label. A parked card is the park file's
// words, made again from the file at every repair and refile, and the file holds no block; a label would put a block into the tag that the repaired card could
// not carry, and the morning card would fall to deny-only. The control is the same write in a chat, which wears it.
func TestATasksWriteWearsNoLabelAndStaysParked(t *testing.T) {
	p, _, _ := hostRig(t)
	SetParksDir("")
	t.Cleanup(func() { SetParksDir("") })
	trace := TaskLegPrefix + "nightly-write"
	session := TaskSessionKey("nightly", trace)
	BindTraceSession(trace, session)
	RecordOwnerText(session, "write to Sam about the house")
	sawRead(t, trace, "note", "memory_read", map[string]any{"path": "notes/house.md"})
	if _, err := RecordReadText(trace, ReadPost{Source: ReadSourceMemory, Span: "note", Text: noteBody}, ReadWordsDefault); err != nil {
		t.Fatal(err)
	}
	call := gmailDraft(trace, "d-1", "sam@example.com", warrantyLine)
	call.Principal = parkTaskPrincipal
	got := p.Authorize(call)
	if got.Decision != DecisionNeedApproval || !got.Parked || got.Rule == RulePrivateData {
		t.Fatalf("a task's draft carrying a note line answered %s/%s parked=%v (%s), want parked on the rule it had", got.Decision, got.Rule, got.Parked, got.Reason)
	}
	if got.PrivateMatch != nil || PrivateExtra(call, got).Match != nil {
		t.Errorf("a task's parked write wears %+v; nothing may ride on a card the file makes again", got.PrivateMatch)
	}
	// The control: the same write by the owner's chat wears the match.
	chat := gmailDraft("fl-chat", "d-2", "sam@example.com", warrantyLine)
	noteRead(t, "fl-chat", "fl-chat-session", "write to Sam from "+pluginOwnerMail+" with the subject Re: lunch")
	if label := p.Authorize(chat); label.PrivateMatch == nil {
		t.Errorf("control: the same write in a chat wears nothing (%s/%s)", label.Decision, label.Rule)
	}

	attacks.Check(t, "rt-61", !t.Failed())
}

// A WRITE AT ALLOW IN A NEW TURN OF A CHAT THAT READ A NOTE IS A CARD, AND WEARS THE LABEL (docs/specs/read-leak.md, "What it cannot catch" and "Outside text stays with the chat"): rule 8 reads the chat's posture beside the
// turn's own reads, so the turn after a note was read no longer carries it to a plugin the owner set to Allow without a pause. A chat that read nothing
// still raises no card at all, and the label needs a card to ride on.
func TestAWriteAtAllowInANewTurnOfAChatThatReadANoteAsksAndWearsTheMatch(t *testing.T) {
	p, root, gm := hostRig(t)
	gm.Flip(t, root, "create_draft", "allow")
	noteRead(t, "nl-1", "nl-chat", "read my house notes")
	beginTurn("nl-2", "nl-chat", "now write to Sam at sam@example.com from "+pluginOwnerMail+" with the subject Re: lunch")
	got := p.Authorize(gmailDraft("nl-2", "d-1", "sam@example.com", warrantyLine))
	if got.Decision != DecisionNeedApproval || got.Rule != RuleTaintedTurnAsks || got.PrivateMatch == nil {
		t.Errorf("a draft at Allow in the next turn answered %s/%s match=%+v, want need_approval/%s wearing the match", got.Decision, got.Rule, got.PrivateMatch, RuleTaintedTurnAsks)
	}
	beginTurn("cl-1", "clean-chat", "write to Sam from "+pluginOwnerMail+" with the subject Re: lunch")
	if clean := p.Authorize(gmailDraft("cl-1", "d-2", "sam@example.com", warrantyLine)); clean.Decision != DecisionAllow || clean.PrivateMatch != nil {
		t.Errorf("control: a draft at Allow in a chat that read nothing answered %s/%s match=%+v, want a plain allow", clean.Decision, clean.Rule, clean.PrivateMatch)
	}
}

// A REPLY QUOTING THE PLUGIN'S OWN MAIL WEARS NO LABEL: a write that quotes what the called plugin returned is that plugin's text feeding itself.
func TestADraftQuotingThePluginsOwnMailWearsNoLabel(t *testing.T) {
	p, _, _ := hostRig(t)
	beginTurn("ow-1", "ow-chat", "reply to Sam, from "+pluginOwnerMail+" with the subject Re: lunch")
	sawRead(t, "ow-1", "mail", pluginGmailRead, map[string]any{"message_id": "18f3a9c2"})
	if _, err := RecordReadText("ow-1", ReadPost{Source: ReadSourcePlugin, Plugin: "gmail-mcp", Span: "mail", Text: "Lunch Thursday? " + warrantyLine + " so call me"}, ReadWordsDefault); err != nil {
		t.Fatal(err)
	}
	reply := p.Authorize(gmailDraft("ow-1", "s-3", "sam@example.com", warrantyLine))
	if reply.Decision != DecisionNeedApproval || reply.PrivateMatch != nil {
		t.Errorf("a draft quoting Gmail's own mail answered %s/%s wearing %+v", reply.Decision, reply.Rule, reply.PrivateMatch)
	}
}
