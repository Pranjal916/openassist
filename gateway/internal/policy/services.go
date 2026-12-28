package policy

import (
	"bytes"
	"encoding/json"
	"fmt"
	"sort"
	"strings"
)

// CalleeSentinel is the one callee whose callers the policy's `services` block names: the sentinel's
// own socket, where a connection is named by SO_PEERCRED (internal/hops).
const CalleeSentinel = "sentinel"

// calleeVault is the other callee the block names. Its grants are read by the vault (hostd/identity.py),
// not by this build, which only holds the block to being an object so one file serves both readers.
const calleeVault = "vault"

// ServiceGrants is `services.sentinel`: for each service the hop table names as a caller of the
// sentinel, the routes it may reach. An entry is an exact route ("/reload") or, with a trailing
// slash, every route under that prefix ("/turns/"). Nil means the block is absent.
type ServiceGrants map[string][]string

// ParseServices reads the `services` block of a policy file. Absent is (nil, nil); the caller
// that needs it (a gateway behind a hop table) refuses on nil. Anything else that is not
// {"sentinel": {"<caller>": ["/route", ...]}} refuses naming the key.
func ParseServices(raw json.RawMessage) (ServiceGrants, error) {
	if len(raw) == 0 || string(bytes.TrimSpace(raw)) == "null" {
		return nil, nil
	}
	var callees map[string]json.RawMessage
	if err := strictJSON(raw, &callees); err != nil {
		return nil, fmt.Errorf("services must be an object keyed by callee: %v", err)
	}
	for callee := range callees {
		switch callee {
		case CalleeSentinel:
		case calleeVault:
			var vault map[string]json.RawMessage
			if err := strictJSON(callees[callee], &vault); err != nil {
				return nil, fmt.Errorf("services.%s must be an object keyed by caller: %v", calleeVault, err)
			}
		default:
			return nil, fmt.Errorf("services.%s: only services.%s and services.%s are known to this build",
				callee, CalleeSentinel, calleeVault)
		}
	}
	body, ok := callees[CalleeSentinel]
	if !ok {
		return nil, fmt.Errorf("services.%s is required when services is present", CalleeSentinel)
	}
	var callers map[string][]string
	if err := strictJSON(body, &callers); err != nil {
		return nil, fmt.Errorf("services.%s must map each caller to a list of routes: %v", CalleeSentinel, err)
	}
	out := ServiceGrants{}
	for caller, routes := range callers {
		key := fmt.Sprintf("services.%s.%s", CalleeSentinel, caller)
		if len(routes) == 0 {
			return nil, fmt.Errorf("%s lists no route (remove the caller from the hop table instead)", key)
		}
		seen := map[string]bool{}
		for _, route := range routes {
			if !strings.HasPrefix(route, "/") || strings.ContainsAny(route, "?#") ||
				strings.Contains(route, "..") || strings.Contains(route, "//") || strings.TrimSpace(route) != route {
				return nil, fmt.Errorf("%s: %q is not a route (an absolute path, no query, no ..)", key, route)
			}
			if seen[route] {
				return nil, fmt.Errorf("%s: %q is listed twice", key, route)
			}
			seen[route] = true
		}
		out[caller] = append([]string(nil), routes...)
	}
	return out, nil
}

// Allows reports whether the named service may reach path.
func (g ServiceGrants) Allows(caller, path string) bool {
	for _, route := range g[caller] {
		if path == route || (strings.HasSuffix(route, "/") && strings.HasPrefix(path, route)) {
			return true
		}
	}
	return false
}

// CheckCallers refuses a block that does not match the hop table's callers of the sentinel: a
// caller with no entry would be admitted to the socket and granted nothing, and an entry naming a
// service the table does not admit grants a route to no one. Both are a policy and a table that
// disagree. The error names the key.
func (g ServiceGrants) CheckCallers(callers []string) error {
	if g == nil {
		return fmt.Errorf("services.%s is required in the policy file when the hop table admits callers "+
			"to the sentinel (config/policy.json ships it); it lists the routes each of %v may reach",
			CalleeSentinel, callers)
	}
	known := map[string]bool{}
	for _, c := range callers {
		known[c] = true
		if _, ok := g[c]; !ok {
			return fmt.Errorf("services.%s.%s is missing: the hop table admits %s to the sentinel, "+
				"so the policy must say which routes it may reach", CalleeSentinel, c, c)
		}
	}
	var extra []string
	for c := range g {
		if !known[c] {
			extra = append(extra, c)
		}
	}
	sort.Strings(extra)
	if len(extra) > 0 {
		return fmt.Errorf("services.%s.%s names a service the hop table does not list as a caller of "+
			"the sentinel", CalleeSentinel, extra[0])
	}
	return nil
}

// Differs returns the key of the first difference between two blocks ("" when equal), so a
// /reload that changes the block is refused naming it.
func (g ServiceGrants) Differs(other ServiceGrants) string {
	if (g == nil) != (other == nil) {
		return "services." + CalleeSentinel
	}
	names := map[string]bool{}
	for c := range g {
		names[c] = true
	}
	for c := range other {
		names[c] = true
	}
	var sorted []string
	for c := range names {
		sorted = append(sorted, c)
	}
	sort.Strings(sorted)
	for _, c := range sorted {
		a, b := append([]string(nil), g[c]...), append([]string(nil), other[c]...)
		sort.Strings(a)
		sort.Strings(b)
		if strings.Join(a, "\n") != strings.Join(b, "\n") || len(a) != len(b) {
			return fmt.Sprintf("services.%s.%s", CalleeSentinel, c)
		}
	}
	return ""
}
