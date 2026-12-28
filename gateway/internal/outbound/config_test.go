package outbound

import (
	"strconv"
	"strings"
	"testing"
)

func policyWith(drop, set string) []byte {
	var parts []string
	for _, s := range Settings {
		if s.Key == drop {
			continue
		}
		parts = append(parts, `"`+s.Key+`": `+strconv.Itoa(boundFor(s)))
	}
	if set != "" {
		parts = append(parts, set)
	}
	return []byte(`{"edge": {` + strings.Join(parts, ", ") + `}}`)
}

// boundFor is twice the default, so the default sits inside it.
func boundFor(s Setting) int { return s.Default * 2 }

func TestTheBoundsRefuseWhatIsMissingInvalidOrUnknownNamingTheKey(t *testing.T) {
	if _, err := ParseBounds(policyWith("", "")); err != nil {
		t.Fatalf("control, a complete block: %v", err)
	}
	for _, s := range Settings {
		if _, err := ParseBounds(policyWith(s.Key, "")); err == nil || !strings.Contains(err.Error(), "edge."+s.Key) {
			t.Errorf("a block without %s: %v, want a refusal naming it", s.Key, err)
		}
		if _, err := ParseBounds(policyWith(s.Key, `"`+s.Key+`": 0`)); err == nil || !strings.Contains(err.Error(), "edge."+s.Key) {
			t.Errorf("%s = 0: %v, want a refusal naming it", s.Key, err)
		}
	}
	if _, err := ParseBounds(policyWith("", `"surprise": 1`)); err == nil || !strings.Contains(err.Error(), "edge.surprise") {
		t.Errorf("an unknown bound: %v", err)
	}
	if _, err := ParseBounds([]byte(`{}`)); err == nil || !strings.Contains(err.Error(), "edge is required") {
		t.Errorf("no edge block: %v", err)
	}
}

func TestAKnobOverItsBoundOrNotAnIntegerRefusesNamingTheKnob(t *testing.T) {
	bounds, _ := ParseBounds(policyWith("", ""))
	for _, s := range Settings {
		env := map[string]string{s.Env: strconv.Itoa(bounds[s.Key] + 1)}
		if _, err := ParseConfig(func(k string) string { return env[k] }, bounds); err == nil ||
			!strings.Contains(err.Error(), s.Env) || !strings.Contains(err.Error(), "edge."+s.Key) {
			t.Errorf("%s past its bound: %v", s.Env, err)
		}
		env[s.Env] = "twelve"
		if _, err := ParseConfig(func(k string) string { return env[k] }, bounds); err == nil || !strings.Contains(err.Error(), s.Env) {
			t.Errorf("%s = twelve: %v", s.Env, err)
		}
		env[s.Env] = strconv.Itoa(bounds[s.Key])
		if _, err := ParseConfig(func(k string) string { return env[k] }, bounds); err != nil {
			t.Errorf("control, %s at its bound: %v", s.Env, err)
		}
	}
}

func TestADefaultOverItsBoundRefusesToStart(t *testing.T) {
	bounds, _ := ParseBounds(policyWith("", ""))
	bounds["body_bytes_max"] = 10 // below the 200000 default
	if _, err := ParseConfig(func(string) string { return "" }, bounds); err == nil ||
		!strings.Contains(err.Error(), "OPENASSIST_EDGE_BODY_BYTES") {
		t.Fatalf("a default over a tighter bound: %v", err)
	}
}
