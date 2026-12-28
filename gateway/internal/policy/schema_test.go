package policy

import (
	"encoding/json"
	"fmt"
	"os"
	"reflect"
	"sort"
	"strings"
	"testing"
)

// contracts/policy.schema.json DESCRIBES THIS PACKAGE'S Policy STRUCT, WHICH IS THE AUTHORITY. The struct is decoded with
// DisallowUnknownFields, so every object it types is closed; the schema must name exactly the json tags of each, close each, and leave
// open only the blocks the struct keeps raw for the Python side. The Python half (`tests/contract/test_policy_schema.py`) checks the
// shipped file and the vectors against the schema; this half checks the vectors against the reader.
const (
	policySchemaPath  = "../../../contracts/policy.schema.json"
	policyVectorsPath = "../../../contracts/vectors/policy.json"
)

var rawMessageType = reflect.TypeOf(json.RawMessage{})

func loadPolicySchema(t *testing.T) map[string]any {
	t.Helper()
	raw, err := os.ReadFile(policySchemaPath)
	if err != nil {
		t.Fatal(err)
	}
	var schema map[string]any
	if err := json.Unmarshal(raw, &schema); err != nil {
		t.Fatal(err)
	}
	return schema
}

// resolve follows a `#/$defs/<name>` ref of the schema's own; a property beside the ref (its description) is not a rule.
func resolve(root, node map[string]any) map[string]any {
	ref, ok := node["$ref"].(string)
	if !ok {
		return node
	}
	return root["$defs"].(map[string]any)[strings.TrimPrefix(ref, "#/$defs/")].(map[string]any)
}

// jsonTags is the name each field of a struct is decoded from, by the field; a field the decoder never fills (`-`, unexported) is left out.
func jsonTags(typ reflect.Type) map[string]reflect.StructField {
	tags := map[string]reflect.StructField{}
	for i := 0; i < typ.NumField(); i++ {
		field := typ.Field(i)
		name, _, _ := strings.Cut(field.Tag.Get("json"), ",")
		if !field.IsExported() || name == "-" {
			continue
		}
		if name == "" {
			name = field.Name
		}
		tags[name] = field
	}
	return tags
}

// schemaDrift is every place the struct `typ` and the schema `node` disagree, under the path `at`.
func schemaDrift(root, node map[string]any, typ reflect.Type, at string) []string {
	for typ.Kind() == reflect.Pointer {
		typ = typ.Elem()
	}
	node = resolve(root, node)
	switch {
	case typ == rawMessageType:
		if node["additionalProperties"] == false || node["properties"] != nil {
			return []string{at + ": the struct keeps this block raw for its other reader, so the schema must not close it"}
		}
		return nil
	case typ.Kind() == reflect.Map:
		sub, ok := node["additionalProperties"].(map[string]any)
		if !ok {
			return []string{at + ": a map in the struct is an object whose values the schema types under additionalProperties"}
		}
		return schemaDrift(root, sub, typ.Elem(), at+".*")
	case typ.Kind() == reflect.Slice && typ.Elem().Kind() == reflect.Struct:
		sub, ok := node["items"].(map[string]any)
		if !ok {
			return []string{at + ": a list of objects in the struct needs items in the schema"}
		}
		return schemaDrift(root, sub, typ.Elem(), at+"[]")
	case typ.Kind() != reflect.Struct:
		return nil
	}
	var drift []string
	if node["additionalProperties"] != false {
		drift = append(drift, at+": the reader refuses an unknown key here, so the schema must say additionalProperties: false")
	}
	props, _ := node["properties"].(map[string]any)
	tags := jsonTags(typ)
	names := make([]string, 0, len(tags))
	for name := range tags {
		names = append(names, name)
	}
	sort.Strings(names)
	for _, name := range names {
		sub, ok := props[name].(map[string]any)
		if !ok {
			drift = append(drift, fmt.Sprintf("%s.%s: the struct reads this key (%s.%s) and the schema has no property for it", at, name, typ.Name(), tags[name].Name))
			continue
		}
		drift = append(drift, schemaDrift(root, sub, tags[name].Type, at+"."+name)...)
	}
	for name := range props {
		if _, ok := tags[name]; !ok {
			drift = append(drift, fmt.Sprintf("%s.%s: the schema names a key no field of %s reads", at, name, typ.Name()))
		}
	}
	sort.Strings(drift)
	return drift
}

func TestThePolicySchemaNamesExactlyTheKeysTheStructReadsAtEveryObject(t *testing.T) {
	schema := loadPolicySchema(t)
	for _, problem := range schemaDrift(schema, schema, reflect.TypeOf(Policy{}), "$") {
		t.Error(problem)
	}
}

// The control: a struct with one field more than the schema, and the schema with one property more than the struct, are each caught.
func TestTheSchemaDriftCheckCatchesAFieldWithoutAPropertyAndAPropertyWithoutAField(t *testing.T) {
	schema := loadPolicySchema(t)
	typ := reflect.StructOf(append(fieldsOf(reflect.TypeOf(Policy{})), reflect.StructField{
		Name: "Extra", Type: reflect.TypeOf(0), Tag: `json:"a_new_rail"`}))
	got := strings.Join(schemaDrift(schema, schema, typ, "$"), "\n")
	if !strings.Contains(got, "$.a_new_rail: the struct reads this key") {
		t.Errorf("a field with no schema property was not caught: %q", got)
	}
	props := schema["properties"].(map[string]any)
	props["a_retired_rail"] = map[string]any{"type": "integer"}
	got = strings.Join(schemaDrift(schema, schema, reflect.TypeOf(Policy{}), "$"), "\n")
	if !strings.Contains(got, "$.a_retired_rail: the schema names a key no field") {
		t.Errorf("a schema property with no field was not caught: %q", got)
	}
}

func fieldsOf(typ reflect.Type) []reflect.StructField {
	fields := make([]reflect.StructField, 0, typ.NumField())
	for i := 0; i < typ.NumField(); i++ {
		if field := typ.Field(i); field.IsExported() {
			fields = append(fields, field)
		}
	}
	return fields
}

// schemaRules is `{"<pointer>/<keyword>": value}` for every bound, enum and pattern the schema writes (tests/contract/lockstep.py's `rules`).
func schemaRules(node any, at string, found map[string]any) map[string]any {
	switch v := node.(type) {
	case map[string]any:
		for key, value := range v {
			switch key {
			case "minimum", "maximum", "enum", "const", "pattern", "minItems", "maxItems", "minProperties", "maxProperties", "minLength", "maxLength":
				found[at+"/"+key] = value
			default:
				schemaRules(value, at+"/"+key, found)
			}
		}
	case []any:
		for i, value := range v {
			schemaRules(value, fmt.Sprintf("%s/%d", at, i), found)
		}
	}
	return found
}

func TestEveryBoundAndChoiceOfThePolicySchemaIsTheReadersOwn(t *testing.T) {
	top, defs := "/properties", "/$defs"
	want := map[string]any{
		top + "/version/minimum":                                                 6, // validate()'s floor
		top + "/approval_max_age_secs/minimum":                                   0,
		top + "/namespaces/minProperties":                                        1,
		top + "/jobs/propertyNames/pattern":                                      jobName.String(),
		top + "/turn_ttl_secs_max/minimum":                                       1,
		top + "/turn_ttl_secs_max/maximum":                                       MaxTTLSecs,
		top + "/max_live_caller_keys/minimum":                                    1,
		top + "/max_live_caller_keys/maximum":                                    MaxLiveCallerKeysCeiling,
		top + "/per_caller_queue_depth/minimum":                                  1,
		top + "/per_caller_queue_depth/maximum":                                  PerCallerQueueDepthCeiling,
		top + "/max_subagent_depth/minimum":                                      1,
		top + "/max_subagent_slots/minimum":                                      1,
		top + "/max_action_len/minimum":                                          MinActionLen,
		top + "/max_action_len/maximum":                                          MaxActionLenCeiling,
		top + "/run_grant_ttl_secs/minimum":                                      MinRunGrantTTLSecs,
		top + "/run_grant_ttl_secs/maximum":                                      MaxRunGrantTTLSecs,
		top + "/max_bash_seconds/minimum":                                        1,
		top + "/shell_reader/enum":                                               []any{ShellReaderOff, ShellReaderShadow},
		top + "/recipient_from_outside/enum":                                     []any{RecipientAsk, RecipientDeny},
		defs + "/job/properties/ttl_secs_max/minimum":                            1,
		defs + "/job/properties/ttl_secs_max/maximum":                            MaxTTLSecs,
		defs + "/jobOutbound/properties/method/enum":                             []any{"GET", "POST", "PUT"},
		defs + "/jobRead/properties/streams/minItems":                            1,
		defs + "/jobRead/properties/days_back_max/minimum":                       0,
		defs + "/jobRead/properties/days_back_max/maximum":                       MaxJobReadDaysBack,
		defs + "/handles/properties/mode/enum":                                   []any{HandlesObserve, HandlesAsk},
		defs + "/handles/properties/urls_per_body_max/minimum":                   1,
		defs + "/handles/properties/urls_per_begin_max/minimum":                  1,
		defs + "/handles/properties/per_trace_max/minimum":                       1,
		defs + "/markedArguments/additionalProperties/minProperties":             1,
		defs + "/markedArguments/additionalProperties/additionalProperties/enum": []any{OutboundQuery, OutboundURL},
		defs + "/privateCheck/properties/mode/enum":                              []any{PrivateObserve, PrivateDecide},
		defs + "/readCheck/properties/words/minimum":                             MinReadWords,
		defs + "/readCheck/properties/words/maximum":                             MaxReadWords,
		defs + "/readCheck/properties/mode/enum":                                 []any{PrivateObserve, PrivateDecide},
		defs + "/outsideSpans/properties/memory_write/enum":                      []any{OutsideAsk, OutsideLabel},
		defs + "/outsideSpans/properties/web/enum":                               []any{OutsideObserve, OutsideDecide},
	}
	got := schemaRules(loadPolicySchema(t), "", map[string]any{})
	normal := func(v any) string { b, _ := json.Marshal(v); return string(b) }
	for key, value := range want {
		if normal(got[key]) != normal(value) {
			t.Errorf("%s: the schema says %s, the reader %s", key, normal(got[key]), normal(value))
		}
	}
	for key := range got {
		if _, ok := want[key]; !ok {
			t.Errorf("%s: a rule of the schema no constant of the reader pins", key)
		}
	}
}

// readPolicyDocument is the reader's own answer for one document: the strict decode, then validate(). The overlay and the plugin store are
// LoadPolicy's other inputs and no part of the file's shape.
func readPolicyDocument(document json.RawMessage) error {
	var p Policy
	if err := strictJSON(document, &p); err != nil {
		return err
	}
	return p.validate()
}

func TestEveryPolicyVectorIsReadAsItSays(t *testing.T) {
	raw, err := os.ReadFile(policyVectorsPath)
	if err != nil {
		t.Fatal(err)
	}
	var vectors struct {
		Accept []struct {
			Name     string          `json:"name"`
			Document json.RawMessage `json:"document"`
		} `json:"accept"`
		Refuse []struct {
			Name     string          `json:"name"`
			Document json.RawMessage `json:"document"`
		} `json:"refuse"`
		// Stricter is what the reader takes and the schema refuses: the decoder matches a key in any case.
		Stricter []struct {
			Name     string          `json:"name"`
			Document json.RawMessage `json:"document"`
		} `json:"stricter"`
	}
	if err := json.Unmarshal(raw, &vectors); err != nil {
		t.Fatal(err)
	}
	if len(vectors.Accept) == 0 || len(vectors.Refuse) == 0 {
		t.Fatal("the corpus is empty")
	}
	for _, v := range vectors.Accept {
		if err := readPolicyDocument(v.Document); err != nil {
			t.Errorf("accept %q: the reader refuses it: %v", v.Name, err)
		}
	}
	for _, v := range vectors.Stricter {
		if err := readPolicyDocument(v.Document); err != nil {
			t.Errorf("stricter %q: the reader refuses it: %v", v.Name, err)
		}
	}
	for _, v := range vectors.Refuse {
		if err := readPolicyDocument(v.Document); err == nil {
			t.Errorf("refuse %q: the reader accepts it", v.Name)
		}
	}
}
