package v1

import (
	"encoding/json"
	"os"
	"reflect"
	"sort"
	"strings"
	"testing"
)

// THE SCHEMA AND THE STRUCTS DESCRIBE THE SAME SHAPE, IN BOTH DIRECTIONS.
//
// `schema.json` is what a second harness is written against. A field the structs have and
// the schema does not is a field nobody outside this module knows they may send; a field the
// schema has and the structs do not is worse — a harness writes it, this gateway's strict
// decoding refuses the request, and the refusal says nothing about why, because the caller
// did exactly what it was told.
//
// Reflection rather than a validator, deliberately: this module is standard library only,
// and what has to agree is the FIELD SET, which reflection can answer exactly. Whether a
// given document is valid is a question for the caller's own tooling.
func TestTheSchemaAndTheStructsDescribeTheSameShape(t *testing.T) {
	body, err := os.ReadFile("schema.json")
	if err != nil {
		t.Fatalf("reading the contract: %v", err)
	}
	var schema struct {
		Defs map[string]struct {
			Properties map[string]json.RawMessage `json:"properties"`
		} `json:"$defs"`
	}
	if err := json.Unmarshal(body, &schema); err != nil {
		t.Fatalf("parsing the contract: %v", err)
	}
	if len(schema.Defs) < 4 {
		t.Fatalf("the contract defines %d types; it describes a request, a decision, an "+
			"effect and a response", len(schema.Defs))
	}

	for name, value := range map[string]any{
		"Request":  Request{},
		"Decision": Decision{},
		"Effect":   Effect{},
		"Response": Response{},
		"Posture":  Posture{},
		// THE THREE ROUTES THAT ANSWER SOMETHING OTHER THAN A DECISION. They were
		// `map[string]any` literals at their call sites and the contract described none of
		// them, so a second harness found three endpoints it had to discover by calling.
		"RedeemRequest":   RedeemRequest{},
		"RedeemResponse":  RedeemResponse{},
		"HealthResponse":  HealthResponse{},
		"ProfileResponse": ProfileResponse{},
		"ReloadResponse":  ReloadResponse{},
		"ReleaseRequest":  ReleaseRequest{},
		"ReleaseResponse": ReleaseResponse{},
		// THE CONSOLE'S READ OF A TRACE'S POSTURE, before it changes memory for a room.
		"ReadPostureRequest":  ReadPostureRequest{},
		"ReadPostureResponse": ReadPostureResponse{},
		// THE APPROVALS PAGE'S LIST AND REVOKE: standing grants, read and taken back.
		"Grant":          Grant{},
		"GrantsResponse": GrantsResponse{},
		"RevokeRequest":  RevokeRequest{},
		"RevokeResponse": RevokeResponse{},
		// THE FOUR /turns/* ROUTES: a capability per turn, rather than a bearer per process.
		"TurnBeginRequest":  TurnBeginRequest{},
		"TurnBeginResponse": TurnBeginResponse{},
		"TurnEndRequest":    TurnEndRequest{},
		"TurnEndResponse":   TurnEndResponse{},
		"TurnCheckRequest":  TurnCheckRequest{},
		"TurnCheckResponse": TurnCheckResponse{},
		"TurnChildRequest":  TurnChildRequest{},
		"TurnChildResponse": TurnChildResponse{},
		// WHAT THE OWNER TYPED WHILE A TURN RAN, said by the console.
		"TurnSayRequest":  TurnSayRequest{},
		"TurnSayResponse": TurnSayResponse{},
		// WHERE THE WORDS IN A CONVERSATION CAME FROM: the receipts the console stores and the turn presents.
		"ThreadSpan":               ThreadSpan{},
		"TurnThreadRequest":        TurnThreadRequest{},
		"TurnThreadResponse":       TurnThreadResponse{},
		"ProvenanceMintRequest":    ProvenanceMintRequest{},
		"ProvenanceMintResponse":   ProvenanceMintResponse{},
		"ProvenanceVerifyRequest":  ProvenanceVerifyRequest{},
		"ProvenanceVerifyResponse": ProvenanceVerifyResponse{},
		"TurnSummaryRequest":       TurnSummaryRequest{},
		"TurnSummaryResponse":      TurnSummaryResponse{},
		// NOTES A SEARCH FOUND FOR THE TURN, told before the model is handed them.
		"TurnRecalledRequest":       TurnRecalledRequest{},
		"TurnRecalledResponse":      TurnRecalledResponse{},
		"ProvenanceSummaryRequest":  ProvenanceSummaryRequest{},
		"ProvenanceSummaryResponse": ProvenanceSummaryResponse{},
		// THE STRINGS OF A PLUGIN'S ANSWER, posted by the turn after the call returns.
		"TurnAnswerRequest":  TurnAnswerRequest{},
		"TurnAnswerResponse": TurnAnswerResponse{},
		// THE ROUTE THAT ANSWERS SOMETHING OTHER THAN A DECISION FOR THE RUNNER'S OWN
		// REPORT: the runner has no network to report an outcome with, so the agent does,
		// over this one.
		"ExecOutcomeRequest":  ExecOutcomeRequest{},
		"ExecOutcomeResponse": ExecOutcomeResponse{},
	} {
		t.Run(name, func(t *testing.T) {
			declared, found := schema.Defs[name]
			if !found {
				t.Fatalf("the contract does not describe %s at all", name)
			}
			inSchema := keys(declared.Properties)
			inGo := jsonFields(reflect.TypeOf(value))

			if missing := difference(inGo, inSchema); len(missing) > 0 {
				t.Errorf("%s has %v and the contract does not mention them. A caller "+
					"written against the contract does not know it may send them.",
					name, missing)
			}
			if extra := difference(inSchema, inGo); len(extra) > 0 {
				t.Errorf("the contract says %s carries %v and it does not. A caller sends "+
					"them, strict decoding refuses the request, and the refusal cannot "+
					"explain itself — the caller did what it was told.", name, extra)
			}
		})
	}
}

// jsonFields is every JSON name a struct writes, following embedded structs the way the
// encoder does — `Response` embeds `Decision`, so the verdict's fields are at the top level
// of the document and must be at the top level of the schema.
func jsonFields(t reflect.Type) []string {
	var out []string
	for i := range t.NumField() {
		field := t.Field(i)
		tag := field.Tag.Get("json")
		if tag == "-" {
			continue
		}
		if field.Anonymous && tag == "" {
			out = append(out, jsonFields(field.Type)...)
			continue
		}
		name := strings.Split(tag, ",")[0]
		if name == "" {
			name = field.Name
		}
		out = append(out, name)
	}
	sort.Strings(out)
	return out
}

func keys(m map[string]json.RawMessage) []string {
	out := make([]string, 0, len(m))
	for name := range m {
		out = append(out, name)
	}
	sort.Strings(out)
	return out
}

func difference(from, without []string) []string {
	skip := map[string]bool{}
	for _, name := range without {
		skip[name] = true
	}
	var out []string
	for _, name := range from {
		if !skip[name] {
			out = append(out, name)
		}
	}
	return out
}

// EVERY ENUM IN THE SCHEMA IS THE GO VOCABULARY, IN BOTH DIRECTIONS.
//
// The test above compares FIELD NAMES, which is what it says it does and is not enough. The
// `mode` enum read `["", "append", "overwrite", "delete"]` while the Go constants were
// `create`, `overwrite`, `delete`, `move`: `append` was a value nothing could ever emit, and
// `create` and `move` were values the contract declared illegal and the gateway sent on
// every `write_note` and every `move_note`. A caller validating against the published
// contract would have rejected the two commonest write effects there are, and this file had
// been green for as long as it had existed.
func TestEveryEnumInTheSchemaIsTheGoVocabulary(t *testing.T) {
	body, err := os.ReadFile("schema.json")
	if err != nil {
		t.Fatalf("reading the contract: %v", err)
	}
	var schema struct {
		Defs map[string]struct {
			Properties map[string]struct {
				Enum []string `json:"enum"`
			} `json:"properties"`
		} `json:"$defs"`
	}
	if err := json.Unmarshal(body, &schema); err != nil {
		t.Fatalf("parsing the contract: %v", err)
	}

	// Each enum in the contract, and the Go values it has to equal. `Base` and `Mode`
	// include the empty string on purpose: it is the zero value and the commonest one on
	// the wire, so a contract that omits it refuses almost every effect.
	for _, want := range []struct {
		def, property string
		values        []string
	}{
		{"Effect", "kind", strs(AllKinds())},
		{"Effect", "certainty", strs(AllCertainties())},
		{"Effect", "relative_to", strs(AllBases())},
		{"Effect", "mode", strs(AllModes())},
		{"Decision", "decision", AllDecisions()},
		{"Response", "decision", AllDecisions()},
		{"Response", "not_run", strs(AllNotRun())},
		{"Response", "outcome", AllSearchOutcomes()},
	} {
		t.Run(want.def+"."+want.property, func(t *testing.T) {
			declared, found := schema.Defs[want.def]
			if !found {
				t.Fatalf("the contract does not describe %s", want.def)
			}
			property, found := declared.Properties[want.property]
			if !found {
				t.Fatalf("the contract does not describe %s.%s", want.def, want.property)
			}
			if len(property.Enum) == 0 {
				t.Fatalf("%s.%s has no enum, so the contract permits any string where this "+
					"build accepts %v", want.def, want.property, want.values)
			}
			inSchema := append([]string(nil), property.Enum...)
			inGo := append([]string(nil), want.values...)
			sort.Strings(inSchema)
			sort.Strings(inGo)
			if strings.Join(inSchema, ",") != strings.Join(inGo, ",") {
				t.Errorf("%s.%s disagrees with the Go constants.\n  contract: %v\n  code:     %v\n\n"+
					"A value in the contract that nothing emits is a shape a caller "+
					"handles and never sees; a value this build sends that the contract "+
					"forbids is a caller rejecting what the gateway answers.",
					want.def, want.property, inSchema, inGo)
			}
		})
	}
}

// strs renders any string-kinded enumeration as plain strings, so one comparison serves all
// of them rather than one per type.
func strs[T ~string](values []T) []string {
	out := make([]string, 0, len(values))
	for _, value := range values {
		out = append(out, string(value))
	}
	return out
}
