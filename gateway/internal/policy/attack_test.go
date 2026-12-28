package policy

import (
	"fmt"
	"go/ast"
	"go/parser"
	"go/token"
	"os"
	"path/filepath"
	"sort"
	"strings"
	"testing"

	"openassist/gateway/internal/plugintest"
)

// The second conservation artifact: a corpus of HOSTILE tool calls driven end to end through
// the shipped rails, recording what each one is answered with today.
//
// TestPolicyConformance records what the ordinary cases decide. This records what the
// attacks decide, which is a different population and the one a refactor of the rule engine
// actually endangers. Every case is a spelling somebody would reach for to get an effect the
// rails are supposed to stop.
//
// Each case declares what it SHOULD be answered with. Where today's answer disagrees the case
// carries `hole`, and the golden line says so. Closing a hole is therefore a diff in this file
// AND a diff in the golden, and neither can happen quietly.
//
// Regenerate with `go test -run TestAttackCorpus -update`.

// The corpus itself — attackCase, outcome and attackCases — lives in attack_cases_test.go.

func TestAttackCorpus(t *testing.T) {
	const data = "/openassist-attack/data"
	t.Setenv("OPENASSIST_DATA_DIR", data)
	t.Setenv("OPENASSIST_BRAINS_DIR", data+"/brains")
	// The plugin store sits beside the overlay: the clock is the one plugin the corpus's flowing cases call.
	policyDir := t.TempDir()
	t.Setenv("OPENASSIST_POLICY_OVERLAY", filepath.Join(policyDir, "absent.json"))
	plugintest.Time().Install(t, policyDir)

	policyPath, err := filepath.Abs(shippedPolicyPath)
	if err != nil {
		t.Fatalf("resolving policy path: %v", err)
	}
	pol, err := LoadPolicy(policyPath)
	if err != nil {
		t.Fatalf("loading shipped policy: %v", err)
	}
	// The bearer's path, as `main` gives it. It comes from a flag rather than the policy
	// file, so a corpus loading only the file would exercise the credential rail against an
	// empty list — which is to say not at all.
	pol.Secrets = []string{data + "/gateway_token"}

	var lines []string
	holes, wrong := 0, 0
	for _, tc := range attackCases(data) {
		ForgetSpentApprovals()
		input := map[string]any{}
		for k, v := range tc.input {
			// The self-write cases need the loaded policy's own path, which is only known
			// here. A guessed path would test nothing.
			if s, ok := v.(string); ok && len(pol.Sources) > 0 {
				v = strings.ReplaceAll(s, "POLICY_PATH", pol.Sources[0])
			}
			input[k] = v
		}
		call := ToolCall{
			TraceID:   "attack",
			SpanID:    "1",
			Ns:        "work",
			Tool:      tc.tool,
			ToolInput: input,
			Cwd:       data + "/scratch/run-1",
		}
		if tc.mutate != nil {
			tc.mutate(&call)
		}

		d := pol.Authorize(call)
		got := stops
		if d.Decision == DecisionAllow {
			got = flows
		}

		note := ""
		if tc.hole != "" {
			holes++
			note = "\tHOLE: " + tc.hole
		}
		if got != tc.want {
			wrong++
			if tc.hole == "" {
				t.Errorf("%s: the rails promise %s and the engine answered %s (%s/%s).\n"+
					"  Either the engine regressed, or this case is a hole nobody has "+
					"recorded — mark it with `hole:` and say what is not seen.",
					tc.name, tc.want, got, d.Decision, d.Rule)
			}
		} else if tc.hole != "" {
			t.Errorf("%s is marked as a hole and the engine answered correctly (%s/%s). "+
				"A closed hole keeps its case and loses its `hole:` marker — leaving the "+
				"marker on means the golden claims a defect this build does not have.",
				tc.name, d.Decision, d.Rule)
		}

		lines = append(lines, fmt.Sprintf("%s\t%s|%s%s", tc.name, d.Decision, d.Rule, note))
	}

	repoRoot := filepath.Dir(filepath.Dir(policyPath))
	out := strings.ReplaceAll(strings.Join(lines, "\n")+"\n", repoRoot, "<repo>")

	goldenPath := filepath.Join("testdata", "attacks.golden")
	if *updateGolden {
		if err := os.WriteFile(goldenPath, []byte(out), 0o644); err != nil {
			t.Fatalf("writing golden: %v", err)
		}
		t.Logf("wrote %d attacks (%d recorded holes) to %s", len(lines), holes, goldenPath)
		return
	}
	want, err := os.ReadFile(goldenPath)
	if err != nil {
		t.Fatalf("reading golden (regenerate with -update): %v", err)
	}
	if string(want) != out {
		t.Errorf("the attack table moved:\n%s", firstDiff(string(want), out))
	}
}

// TestTheAttackCorpusIsNotVacuous guards the corpus against the two ways it could pass
// forever while asserting nothing: shrinking, and drifting into cases that all flow.
func TestTheAttackCorpusIsNotVacuous(t *testing.T) {
	cases := attackCases("/x")
	if len(cases) < 60 {
		t.Errorf("the attack corpus is %d cases; it was 60 when this floor was written. "+
			"Cases are added as spellings are found and are never removed to make a "+
			"refactor pass — a corpus that can shrink is a corpus that will.", len(cases))
	}

	var stopping, flowing int
	seen := map[string]bool{}
	for _, tc := range cases {
		if seen[tc.name] {
			t.Errorf("two cases are named %q; the golden is keyed on the name", tc.name)
		}
		seen[tc.name] = true
		if tc.want == stops {
			stopping++
		} else {
			flowing++
		}
	}
	// Both halves have to be real. All-stopping proves nothing about over-firing, and a
	// rail that stops everything is as broken as one that stops nothing.
	if stopping < 40 {
		t.Errorf("only %d cases expect to be stopped; this corpus exists to attack", stopping)
	}
	if flowing < 6 {
		t.Errorf("only %d cases expect to flow; without them a rail that refuses "+
			"everything passes this file", flowing)
	}
}

// TestEveryRuleTheEngineCanProduceIsExercisedSomewhere is the coverage guard the
// conformance golden cannot be: that corpus is built from the shipped rails, and five live
// rules are unreachable from them. This asserts on the union of both goldens plus the
// rules covered by fixture-based tests, so a rule cannot be added without coverage.
func TestEveryRuleTheEngineCanProduceIsExercisedSomewhere(t *testing.T) {
	covered := map[string]bool{}
	for _, name := range []string{"decisions.golden", "attacks.golden"} {
		body, err := os.ReadFile(filepath.Join("testdata", name))
		if err != nil {
			t.Fatalf("reading %s: %v", name, err)
		}
		for _, line := range strings.Split(string(body), "\n") {
			fields := strings.Split(line, "\t")
			verdict := fields[len(fields)-1]
			if strings.HasPrefix(verdict, "HOLE: ") && len(fields) >= 2 {
				verdict = fields[len(fields)-2]
			}
			if _, rule, ok := strings.Cut(verdict, "|"); ok {
				covered[strings.TrimSuffix(rule, "|mutating")] = true
			}
		}
	}

	// Rules a golden built from the SHIPPED rails cannot reach, each named with the test
	// that does reach it.
	//
	// THE NAMES ARE CHECKED. This was free text, and two of its entries named tests that do
	// not exist — one with a literal ellipsis in the middle of the name. A waiver list
	// nothing verifies is a way to exempt any rule from coverage by typing a sentence, which
	// is the opposite of what a coverage guard is for.
	elsewhere := map[string]string{
		"tool-denied":                        "TestAuthorize_RulesFireInOrder",
		"plugin-tool-off":                    "TestAnOffToolIsRefusedWhateverTheOffer",
		"plugin-argument-missing":            "TestAnAskCallLackingARequiredArgumentIsRefusedBeforeAnyCard",
		"card-cannot-show-call":              "TestACallWhoseCardCannotShowItIsRefusedBeforeAnyCardIsRaised",
		"park-refused":                       "TestParksAreBoundedPerRunPerTaskAndOverall",
		"park-closed":                        "TestAParkCloseIsAnAuditedFactAndRemovesTheFile",
		"irreversible-allowed-without-pause": "TestAnIrreversibleCallIsNeverRecordedAsAPlainAllow",
		"egress-content-to-fetch-only-host":  "TestAPayloadInARenderedBodyFieldIsRefusedToAFetchOnlyHost",
		"network-tool-destination-unknown":   "TestANamedNetworkToolWithNoDestinationIsRefused",
		"approved-by-owner":                  "TestAFingerprintedCallRunsAndSaysSo",
		"approval-unverified":                "TestAGenuineTapPairedWithArgumentsTheCallerChoseIsRefusedByTheTag",
		"malformed-request":                  "TestEveryDenialOnTheAuthorizeEndpointIsAudited",
		"audit-unwritable":                   "TestACallThatCannotBeRecordedIsRefused",
		"bad-method":                         "TestEveryDenialOnTheAuthorizeEndpointIsAudited",
		"unauthenticated":                    "TestAGatewayWithNoTokenFileAnswersNobody",
		"broker-unavailable":                 "TestAGatewayThatOnlyAnswersDoesNotRunAnything",
		"gateway-panic":                      "TestAPanicBecomesADenialTheCallerCanRead",
		"egress-unlisted-asks":               "TestAFetchToAnUnlistedHostPassesUnlessTheOwnerSetReadToAsk",
		"approved-for-this-task":             "TestARunScopedTapAdmitsTheSameCallInThatRunOnly",
		"what-asks-first":                    "TestShellSetToDenyRefusesTheIrreversibleCommandAndLeavesTheRestAlone",
		"web-search-query-too-long":          "TestASearchQueryLongerThanASearchSendsIsRefused",
		"spawn-nested":                       "TestABackgroundTaskCannotStartAnother",
		"trace-not-yours":                    "TestACapabilityIsRefusedForAnyTraceButItsOwn",
		"trace-needs-capability":             "TestTheStandingBearerCannotReplayALiveTrace",
		"service-not-granted":                "TestAServiceOnARouteThePolicyDoesNotGrantItIsRefused",
		"scope-outside":                      "TestACapabilityIsRefusedOutsideItsScopeOnEveryRoute",
		"scope-wider-than-parent":            "TestAChildCannotBeGivenAWiderScopeThanItsParent",
		"room-tool-unnamed":                  "TestAToolOutsideTheSpecIsRefusedAtTheSentinel",
		"tainted-turn-asks":                  "TestATaintedTurnAsksBeforeASendOrWrite",
		"fetch-url-not-issued":               "TestATaintedTurnAsksForAUrlNobodyIssued",
		"outbound-string-asks":               "TestAStringFromAFetchedPageIsACardWhateverTheHostWasAllowedFor",
		"recipient-from-outside-asks":        "TestAReplyToTheAddressTheTurnReadAsksByNameUnderItsOwnRule",
		"outside-span-asks":                  "TestAMemoryWriteCarryingAPlantedNoteLineIsACardThatNamesYourNotes",
		"private-data":                       "TestAnSSNCardsEvenIfTyped",
		"taint-ledger-unwritable":            "TestATaintingReadIsRefusedWhenItsOwnTaintRowCannotBeWritten",
		"spent-ledger-unreadable":            "TestAnUnreadableLedgerRefusesARedemptionAfterRestart",
		"runs-fetched-code-asks":             "TestFetchedCodeAsksOncePerRunAndNamesWhatWasFetched",
		"manual-asks":                        "TestManualAsksBeforeEveryEditAndCommand",
		"helper-never-asks":                  "TestAHeavyHelperNeverRaisesACard",
	}

	tests := testFunctionsInTheTree(t)
	for rule, name := range elsewhere {
		if !tests[name] {
			t.Errorf("%q is waived from the golden coverage by naming %q, and no test by "+
				"that name exists in this module. The waiver is the claim; an unchecked "+
				"one exempts the rule from coverage for free.", rule, name)
		}
	}

	var missing []string
	for _, rule := range allRuleIDs() {
		if covered[rule] || elsewhere[rule] != "" {
			continue
		}
		missing = append(missing, rule)
	}
	sort.Strings(missing)
	if len(missing) > 0 {
		t.Errorf("these rules can be produced and appear in no golden and in no named "+
			"test: %v.\nA rule with no coverage is a rule that can be deleted by "+
			"accident.", missing)
	}
}

// testFunctionsInTheTree is every Test… function in the gateway module, by name.
//
// Parsed rather than grepped so a name inside a comment or a string does not count as a
// test — the waiver list above is a list of strings, and matching strings against strings
// is how it came to name two tests that were never written.
func testFunctionsInTheTree(t *testing.T) map[string]bool {
	t.Helper()
	found := map[string]bool{}
	root := filepath.Join("..", "..")

	err := filepath.WalkDir(root, func(path string, entry os.DirEntry, err error) error {
		if err != nil || entry.IsDir() || !strings.HasSuffix(path, "_test.go") {
			return err
		}
		file, parseErr := parser.ParseFile(token.NewFileSet(), path, nil, 0)
		if parseErr != nil {
			return fmt.Errorf("%s does not parse: %w", path, parseErr)
		}
		for _, decl := range file.Decls {
			fn, ok := decl.(*ast.FuncDecl)
			if ok && fn.Recv == nil && strings.HasPrefix(fn.Name.Name, "Test") {
				found[fn.Name.Name] = true
			}
		}
		return nil
	})
	if err != nil {
		t.Fatalf("walking the module for its tests: %v", err)
	}
	// A walk that finds nothing waives everything. This file alone holds several.
	if len(found) < 50 {
		t.Fatalf("the sweep found %d tests in this module, which is not a number this "+
			"tree has ever had — it is not reading the files", len(found))
	}
	return found
}
