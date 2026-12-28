package outbound

import (
	"bytes"
	"encoding/json"
	"fmt"
	"os"
	"sort"
	"strconv"
	"strings"
	"time"
)

// PolicyPathEnv names the policy file both ends read their `edge` bounds from.
const PolicyPathEnv = "OPENASSIST_POLICY_PATH"

// Setting is one limit: the owner's ceiling in `config/policy.json` under `edge`, the knob that
// sets the working value, and the value used when the knob is unset.
type Setting struct {
	Key     string // the policy key, read as edge.<Key>
	Env     string // the OPENASSIST_EDGE_* knob
	Default int
	Unit    string // what the integer counts, for the documentation
}

// Settings is every limit the edge and its client obey. The order is the order they are checked.
var Settings = []Setting{
	{"fetch_timeout_secs_max", "OPENASSIST_EDGE_FETCH_TIMEOUT_SECS", 30, "seconds"},
	{"body_bytes_max", "OPENASSIST_EDGE_BODY_BYTES", 200_000, "bytes"},
	{"redirect_hops_max", "OPENASSIST_EDGE_REDIRECT_HOPS", 5, "hops"},
	{"drain_bytes_max", "OPENASSIST_EDGE_DRAIN_BYTES", 2 << 20, "bytes"},
	{"dial_secs_max", "OPENASSIST_EDGE_DIAL_SECS", 10, "seconds"},
	{"tls_handshake_secs_max", "OPENASSIST_EDGE_TLS_HANDSHAKE_SECS", 10, "seconds"},
	{"request_secs_max", "OPENASSIST_EDGE_REQUEST_SECS", 10, "seconds"},
	{"request_bytes_max", "OPENASSIST_EDGE_REQUEST_BYTES", 16 << 10, "bytes"},
	{"reply_grace_secs_max", "OPENASSIST_EDGE_REPLY_GRACE_SECS", 5, "seconds"},
	{"shutdown_grace_secs_max", "OPENASSIST_EDGE_SHUTDOWN_GRACE_SECS", 5, "seconds"},
	{"search_results_max", "OPENASSIST_EDGE_SEARCH_RESULTS", 8, "results"},
	{"search_title_chars_max", "OPENASSIST_EDGE_SEARCH_TITLE_CHARS", 140, "characters"},
	{"search_snippet_chars_max", "OPENASSIST_EDGE_SEARCH_SNIPPET_CHARS", 240, "characters"},
	// A `fetch_source` download (a repo tarball, a wheel, an npm tarball) is kept up to this, apart from a page's body_bytes_max.
	// It streams through as frames (frames.go) and lands on the runner's disk, so the bound is a size a person's own clone
	// would reach, not what fits in a process's memory.
	{"source_bytes_max", "OPENASSIST_EDGE_SOURCE_BYTES", 200 << 20, "bytes"},
	// How long one `fetch_source` download may take, apart from a page's fetch_timeout_secs_max: a large tarball is minutes.
	{"source_secs_max", "OPENASSIST_EDGE_SOURCE_SECS", 300, "seconds"},
}

// Bounds is `config/policy.json` `edge`: the owner's ceilings, by key.
type Bounds map[string]int

// Config is the working values, by key, each already checked against its bound.
type Config map[string]int

// ParseBounds reads the `edge` object out of a policy file's text, strictly: a missing key, a
// value that is not a positive integer and a key this build does not know all refuse, naming
// edge.<key>.
func ParseBounds(policy []byte) (Bounds, error) {
	var top struct {
		Edge json.RawMessage `json:"edge"`
	}
	if err := json.Unmarshal(policy, &top); err != nil {
		return nil, fmt.Errorf("the policy file is not JSON: %v", err)
	}
	if len(top.Edge) == 0 {
		return nil, fmt.Errorf("edge is required in the policy file (the owner's bounds on the edge)")
	}
	var raw map[string]json.RawMessage
	if err := json.NewDecoder(bytes.NewReader(top.Edge)).Decode(&raw); err != nil {
		return nil, fmt.Errorf("edge must be an object: %v", err)
	}
	out := Bounds{}
	known := map[string]bool{}
	for _, s := range Settings {
		known[s.Key] = true
		text, ok := raw[s.Key]
		if !ok {
			return nil, fmt.Errorf("edge.%s is required and must be a positive integer", s.Key)
		}
		n, err := strconv.Atoi(strings.TrimSpace(string(text)))
		if err != nil || n <= 0 {
			return nil, fmt.Errorf("edge.%s must be a positive integer, got %s", s.Key, text)
		}
		out[s.Key] = n
	}
	var extra []string
	for key := range raw {
		if !known[key] {
			extra = append(extra, key)
		}
	}
	if len(extra) > 0 {
		sort.Strings(extra)
		return nil, fmt.Errorf("edge.%s is not a bound this build knows", extra[0])
	}
	return out, nil
}

// LoadBounds reads the policy file at path.
func LoadBounds(path string) (Bounds, error) {
	if path == "" {
		return nil, fmt.Errorf("%s is not set; the edge reads its bounds from the policy file", PolicyPathEnv)
	}
	data, err := os.ReadFile(path)
	if err != nil {
		return nil, fmt.Errorf("%s=%q cannot be read: %v", PolicyPathEnv, path, err)
	}
	b, err := ParseBounds(data)
	if err != nil {
		return nil, fmt.Errorf("%s: %v", path, err)
	}
	return b, nil
}

// ParseConfig reads the knobs through getenv, each clamped by its bound. The first bad value
// refuses, naming its knob.
func ParseConfig(getenv func(string) string, b Bounds) (Config, error) {
	c := Config{}
	for _, s := range Settings {
		n := s.Default
		if v := strings.TrimSpace(getenv(s.Env)); v != "" {
			var err error
			n, err = strconv.Atoi(v)
			if err != nil || n <= 0 {
				return nil, fmt.Errorf("%s=%q must be a positive integer", s.Env, v)
			}
		}
		if bound := b[s.Key]; n > bound {
			return nil, fmt.Errorf("%s=%d is over the policy bound edge.%s=%d", s.Env, n, s.Key, bound)
		}
		c[s.Key] = n
	}
	return c, nil
}

// Secs is a seconds setting as a duration.
func (c Config) Secs(key string) time.Duration { return time.Duration(c[key]) * time.Second }

// Differs reports the first key whose bound differs between two sets, or "".
func (b Bounds) Differs(other Bounds) string {
	for _, s := range Settings {
		if b[s.Key] != other[s.Key] {
			return "edge." + s.Key
		}
	}
	return ""
}

// Defaults is the working values when no knob is set.
func Defaults() Config {
	c := Config{}
	for _, s := range Settings {
		c[s.Key] = s.Default
	}
	return c
}

// ReplyLimit is the most bytes a JSON reply from the edge is read for: the body bound plus the
// request size bound (which bounds the URLs and result lines that ride with it), each at JSON's
// worst case of six bytes per byte (\u00XX). A source download is not a JSON reply: it streams as
// frames, held to `source_bytes_max` by the reader (Edge.WithSourceMax). From the owner's bounds,
// not the knobs, so the two ends agree whatever their knobs say.
func (b Bounds) ReplyLimit() int64 {
	const jsonWorstCase = 6
	return jsonWorstCase * int64(b["body_bytes_max"]+b["request_bytes_max"])
}
