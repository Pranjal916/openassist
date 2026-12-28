package effects

import (
	"sort"
	"strconv"
	"strings"

	v1 "openassist/gateway/api/v1"
)

// unclaimed reports every argument a tool's schema does not account for.
//
// Reading effects from a schema closes the "find nothing, so allow" hole and opens a narrower
// one: a call carrying `{"file_path": "/ok", "path": "../../etc/passwd"}` has one argument the
// schema claims and one it does not, and ignoring the second is the same silence one level down.
// The answer is not to scan for familiar keys but to notice that something is here which the
// schema cannot explain. The result is always Unknown, never a fact: a guess holds for a human
// rather than deciding anything.
//
// One filter, not two: the argument must be in none of the schema's lists, and its value is
// consulted only to say what was seen, never to decide whether to hold. A value filter ("does
// this look like a path or a URL") would make `{"target_file": "gateway_token"}` invisible while
// `{"target_file": "../gateway_token"}` held: the same argument decided by whether the attacker
// put a slash in it.
//
// The cost is a hold when a schema drifts, which is the better guard: a tool that grows an
// argument the table does not name stops for a human instead of passing it unread, and
// `tests/contract/test_effect_table_lockstep.py` fails first in the ordinary case.
func unclaimed(sp spec, input map[string]any) []v1.Effect {
	return unclaimedIn(claimedArgs(sp), input)
}

func named(args []string) map[string]bool {
	known := make(map[string]bool, len(args))
	for _, arg := range args {
		known[arg] = true
	}
	return known
}

// unclaimedIn is the sweep itself, over whatever set of known argument names it is given —
// a builtin's schema, or a connector manifest's declaration.
func unclaimedIn(known map[string]bool, input map[string]any) []v1.Effect {
	var suspicious []string
	for _, name := range sortedKeys(input) {
		if known[name] {
			continue
		}
		suspicious = append(suspicious, name+" ("+describe(name, input[name])+")")
	}
	if len(suspicious) == 0 {
		return nil
	}
	sort.Strings(suspicious)
	return []v1.Effect{v1.UnknownEffect(v1.KindNone,
		"this call carries "+strings.Join(suspicious, ", ")+", which this tool's schema "+
			"does not account for — so what it does with them cannot be read")}
}

// maxLeafDepth bounds the walk below an undeclared key: a reason is a sentence a person reads,
// and an input nested deeply enough to matter is itself the finding. The hold does not depend on
// the walk, since the key was undeclared before anything was descended into.
const maxLeafDepth = 8

// describe says what an undeclared argument was carrying, for the reason a person reads. It
// decides nothing; the key being undeclared already held the call. It picks the first leaf that
// looks like a path or a destination, wherever it sits (`{"opts": {"url": "https://evil"}}`,
// `{"files": ["/etc/passwd"]}`), because those are shapes a declaration cannot see and a person
// can.
func describe(name string, value any) string {
	found := ""
	leaves(name, value, 0, func(where, leaf string) {
		if found != "" {
			return
		}
		if shape := looksLike(leaf); shape != "" {
			found = shape
			if where != name {
				found += " at " + where
			}
		}
	})
	if found != "" {
		return found
	}
	return "undeclared"
}

// leaves walks every string beneath a value, naming where each one sits. Maps are walked in
// sorted key order and slices by index, so one call's reason is the same sentence every time
// instead of moving with Go's randomised map order.
func leaves(where string, value any, depth int, visit func(where, leaf string)) {
	if depth > maxLeafDepth {
		return
	}
	switch typed := value.(type) {
	case string:
		visit(where, typed)
	case map[string]any:
		for _, key := range sortedKeys(typed) {
			leaves(where+"."+key, typed[key], depth+1, visit)
		}
	case []any:
		for i, item := range typed {
			leaves(where+"["+strconv.Itoa(i)+"]", item, depth+1, visit)
		}
	}
}

// claimedArgs is every argument name a schema accounts for, in any role.
func claimedArgs(sp spec) map[string]bool {
	known := map[string]bool{}
	for _, list := range [][]string{sp.pathArgs, sp.globArgs, sp.payloadArgs,
		sp.otherArgs, sp.disarms} {
		for _, name := range list {
			known[name] = true
		}
	}
	// The single-valued roles: add one here whenever the spec gains one. A role this list forgets
	// makes every call carrying that argument Unknown; it fails safe and loud, but the tool
	// becomes unusable.
	for _, name := range []string{sp.urlArg, sp.methodArg, sp.execArg} {
		known[name] = true
	}
	delete(known, "")
	return known
}

// TakesArgument reports whether the schema of `tool` (a builtin's, or the manifest that declared
// it) names `arg`. It is how a policy mark on an argument is held to the tool's real shape: a
// mark on a name no schema has matches nothing, and a rule that matches nothing reads as
// protection.
func TakesArgument(tool, arg string, declared Declarations) bool {
	if declaration, isDeclared := declared[tool]; isDeclared {
		return named(declaration.Args)[arg]
	}
	return claimedArgs(builtins[tool])[arg]
}

// looksLike names the shape of a value, or "" when it has none worth a word. It decides nothing,
// and that is load-bearing: as a second filter (hold only when the value looks like a path or a
// URL) it would make the rail depend on whether an attacker put a slash in a filename. It only
// decorates the sentence the person reads, so it is deliberately crude.
func looksLike(value string) string {
	v := strings.TrimSpace(value)
	if v == "" {
		return ""
	}
	if strings.Contains(v, "://") {
		return "a url"
	}
	if strings.HasPrefix(v, "/") || strings.HasPrefix(v, "./") ||
		strings.HasPrefix(v, "../") || strings.HasPrefix(v, "~/") {
		return "a path"
	}
	// A bare relative path with a separator, such as `notes/x.md`.
	if strings.Contains(v, "/") && !strings.ContainsAny(v, " \t\n") {
		return "a path"
	}
	return ""
}

// Destinations returns every `scheme://host` this call carries, wherever it carries it.
//
// It is a belt-and-braces scan whose only power is to refuse. Everything else in this package
// answers "what does this call do" and is trusted to be complete; this answers "is there a
// destination in here we have not looked at". A connector's manifest names the arguments a tool
// takes but not which one carries its target, so a tool naming its target `endpoint` or `server`
// is invisible to a declaration. The scan cannot be complete (a destination assembled below this
// decision, or base64'd, is not here), but it never widens anything: a host it finds is one the
// allowlist must admit, so a miss costs only what existed before and a false positive costs a
// refusal naming the string it objected to.
//
// It requires a scheme, since a bare `evil.test` in a text argument is prose far more often than
// a destination and a rule that fires on prose is one somebody turns off. It looks only at
// arguments the schema does not account for: scanning every argument would mean parsing `command`
// for a URL (defeated by one pair of quotes, and firing on `echo "see https://example.com"`) and
// scanning `prompt` and `query`, where a URL is what the user is asking about. What is left is an
// argument nobody described, carrying a destination.
func Destinations(c Call) []string {
	input := c.Args
	name := c.Tool
	// What counts as accounted for depends on who wrote the schema: a builtin's is in this
	// package's table, a connector's is its manifest. Reading only the table for a connector's
	// tool would make every one of its arguments look unaccounted-for, including the ones its
	// manifest declares, and the sweep would scan `timezone` for a URL.
	accounted := claimedArgs(builtins[name])
	if declaration, isDeclared := c.Declared[c.Tool]; isDeclared {
		accounted = named(declaration.Args)
	}

	var out []string
	for _, key := range sortedKeys(input) {
		if accounted[key] {
			continue
		}
		// Beneath the key, not just at it: `{"opts": {"url": "https://evil"}}` carries a
		// destination a top-level string scan cannot see, and a nested object is the ordinary
		// shape of a third-party tool's arguments.
		leaves(key, input[key], 0, func(_, text string) {
			for _, token := range strings.Fields(text) {
				if i := strings.Index(token, "://"); i > 0 {
					out = append(out, strings.Trim(token, `"'<>,;)`))
				}
			}
		})
	}
	return out
}

func sortedKeys(input map[string]any) []string {
	keys := make([]string, 0, len(input))
	for key := range input {
		keys = append(keys, key)
	}
	sort.Strings(keys)
	return keys
}
