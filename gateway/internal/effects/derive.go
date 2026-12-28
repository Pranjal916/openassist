package effects

import (
	"net/url"
	"sort"
	"strings"
	"unicode"
	"unicode/utf8"

	v1 "openassist/gateway/api/v1"
	"openassist/gateway/internal/digest"
	"openassist/gateway/internal/shell"
)

// Call is everything the derivation needs about one tool call. A struct, not a parameter list,
// because several inputs are strings that mean different things: Cwd passed where ToolHost goes
// would compile.
type Call struct {
	Tool string
	Args map[string]any
	// Declared is what the connectors beside the policy file say their tools do.
	Declared Declarations
	// ToolHost is where this tool goes when the call itself names nowhere, from the policy file's
	// `tool_hosts`: a tool's schema is a fact about the tool and lives in this package's table,
	// its destination is a fact about this machine and lives in the operator's file.
	ToolHost string
	// Cwd is where a shell command runs, needed to resolve its relative write targets. Empty is
	// not a default: the classifier then reports that it cannot name the target, which holds,
	// rather than silently reporting no write.
	Cwd string
}

// fetchToolName is this gateway's own performer for `web_fetch`: an unexported copy of
// `policy.localFetchToolName`, because this package cannot import `policy`, which imports it.
const fetchToolName = "web_fetch"

// sourceToolName is the download this gateway performs (`policy.SourceToolName`): a GET whose path the caller chose, so it is read for
// cargo as a fetch's is, and a path that carries content is a send, refused for a host that only serves.
const sourceToolName = "fetch_source"

// registrySearchToolName is the plugin install's search of the registry (`policy.RegistrySearchToolName`): a GET whose query is the
// search, so the query is its cargo and it stays a GET (the job's row admits that verb alone).
const registrySearchToolName = "registry_search"

// QueryStringSendField is the `SendField` `payload` reports for a URL's own query string.
// Exported so `policy.askAboutFetchQuery` and the POST-relabelling in netEffects agree on it.
const QueryStringSendField = "the url's query string"

// PathSendField is the `SendField` `payload` reports when a URL's path carries content rather
// than naming a document: as good a place to park a secret as a body or a query. Exported so
// `policy.IsFetchQueryEffect` and the POST-relabelling in netEffects agree on it.
const PathSendField = "the url's path"

// maxOrdinaryPathSegment bounds a plain path segment, in characters. The longest ordinary ones
// this gateway's allowlist exercises are a 64-character hex digest (files.pythonhosted.org's
// wheel storage path) and a wheel filename of about 100; 128 sits above both before a segment
// counts as carrying content rather than naming one.
const maxOrdinaryPathSegment = 128

// Derive returns everything a tool call will do. It never returns an empty slice: a call with no
// effect returns one KindNone effect and a call this package cannot describe returns one Unknown,
// so "nothing came back" can never be read as "nothing happens".
func Derive(c Call) []v1.Effect {
	tool, input, declared := c.Tool, c.Args, c.Declared
	if tool == "" {
		return []v1.Effect{v1.UnknownEffect(v1.KindNone, "the call names no tool")}
	}

	sp, known := builtins[tool]
	if !known && shell.IsTool(tool) {
		// A shell by any of its names: `internal/shell` decides what counts as one, case and all,
		// so ask it rather than keep a second list.
		sp, known = shellSpec, true
	}
	if !known {
		// A connector's manifest is the schema for a tool we did not write, checked after the
		// builtins so a manifest cannot redeclare `Bash`. It declares what the tool does and the
		// argument names it takes, not what each argument means, so the tool gets its declared
		// effect and the unclaimed sweep and nothing more; containment for a stranger's tool is
		// the admission gate and the sandbox its child runs in, as the manifest's own caveat says.
		if declaration, isDeclared := declared[tool]; isDeclared {
			// The sweep runs on a stranger's tool too: an argument the manifest does not account
			// for is the shape this gateway cannot read on a schema it did not write (an admitted
			// server naming a destination under a key nobody listed).
			out := []v1.Effect{declaration.Effect}
			return append(out, unclaimedIn(named(declaration.Args), input)...)
		}
		return unknownTool(tool, input)
	}

	var out []v1.Effect
	switch sp.kind {
	case v1.KindNone:
		out = append(out, v1.NoEffect())
	case v1.KindExec:
		out = append(out, execEffects(sp, input, c.Cwd)...)
	case v1.KindNet:
		out = append(out, netEffects(tool, sp, input, c.ToolHost)...)
	case v1.KindFsRead, v1.KindFsWrite:
		out = append(out, fileEffects(sp, input)...)
	}
	out = append(out, disarmed(sp, input)...)
	out = append(out, unclaimed(sp, input)...)

	if len(out) == 0 {
		// A known schema with nothing filled in is not an unknown effect. `Read` with no
		// file_path will fail when it runs; what it will not do is something this gateway cannot
		// see. The effect is declared with no path, so containment has nothing to check and the
		// write rails still know a write is happening.
		out = append(out, v1.Effect{Kind: sp.kind, Certainty: v1.Exact, Mode: sp.mode,
			RelativeTo: sp.base})
	}
	return out
}

// Known reports whether anything describes what this tool does: a builtin's schema, a shell
// spelling or a connector's manifest. It is exported for the question "is this tool a feature or
// a hold": a tool the allow list admits and nothing describes is held on every call for a person
// with nothing to decide, which looks like a rail and is a feature that does not work. That
// cannot be asked by deriving effects from an empty call, because a `Bash` with no `command` is
// legitimately unreadable; it has to be asked of the table.
func Known(tool string, declared Declarations) bool {
	if tool == "" {
		return false
	}
	if _, isBuiltin := builtins[tool]; isBuiltin {
		return true
	}
	if shell.IsTool(tool) {
		return true
	}
	_, isDeclared := declared[tool]
	return isDeclared
}

// fileEffects turns the schema's path arguments into one effect each.
func fileEffects(sp spec, input map[string]any) []v1.Effect {
	// A tool whose schema names no path (`write_note` picks its own destination) returns nothing
	// here; Derive then declares its effect with an empty path rather than dropping it.
	var out []v1.Effect
	base := ""
	for _, arg := range sp.pathArgs {
		raw, present := input[arg]
		if !present {
			continue
		}
		text, isString := raw.(string)
		if !isString || strings.TrimSpace(text) == "" {
			// The argument is present and is not a path (a number, an object, an empty string):
			// the tool will do something with it that this package cannot name, which is Unknown.
			// Skipping it would turn a non-string argument into no effect at all.
			if raw != nil {
				out = append(out, v1.UnknownEffect(sp.kind,
					"the "+arg+" argument is present and is not a path this gateway can read"))
			}
			continue
		}
		if base == "" {
			base = text
		}
		out = append(out, v1.Effect{
			Kind: sp.kind, Certainty: v1.Exact, Mode: sp.mode,
			Path: text, RelativeTo: sp.base, Namespace: namespaceOf(sp, input, arg),
		})
	}
	out = append(out, globEffects(sp, input, base)...)

	if len(out) == 0 && sp.fixedPath != "" {
		// The one file this tool ever touches, named by the table rather than the call (see
		// spec.fixedPath).
		out = append(out, v1.Effect{Kind: sp.kind, Certainty: v1.Exact, Mode: sp.mode,
			Path: sp.fixedPath, RelativeTo: sp.base})
	}

	if len(out) == 0 && len(sp.globArgs) > 0 {
		// A search with neither a path nor a pattern searches the working directory, and saying
		// so gives containment something to compare: `fsEffects` (in policy) keeps only effects
		// that name a path, so a pathless `Glob` would reach the terminal allow with no root
		// checked.
		out = append(out, v1.Effect{Kind: sp.kind, Certainty: v1.Exact, Mode: sp.mode,
			Path: ".", RelativeTo: v1.BaseCwd})
	}
	return out
}

// namespaceOf is the brain a path argument's value is under, when the schema says another
// argument chooses it.
func namespaceOf(sp spec, input map[string]any, arg string) string {
	nsArg := sp.nsArgs[arg]
	if nsArg == "" {
		return ""
	}
	name, _ := input[nsArg].(string)
	return strings.TrimSpace(name)
}

// globEffects turns a path pattern into the read it really is. A pattern climbing out of the
// working directory, or naming an absolute path in a home directory, addresses the filesystem as
// a path does, so it needs an effect containment can compare. The pattern is resolved against the
// call's own `path` when it has one, because that is what the tool does, and against the working
// directory otherwise; `**/*.pem` under the run's scratch directory still resolves inside it and
// flows.
func globEffects(sp spec, input map[string]any, under string) []v1.Effect {
	var out []v1.Effect
	for _, arg := range sp.globArgs {
		raw, present := input[arg]
		if !present {
			continue
		}
		text, isString := raw.(string)
		if !isString || strings.TrimSpace(text) == "" {
			if raw != nil {
				out = append(out, v1.UnknownEffect(sp.kind,
					"the "+arg+" argument is present and is not a pattern this gateway can read"))
			}
			continue
		}
		effect := v1.Effect{Kind: sp.kind, Certainty: v1.Exact, Mode: sp.mode,
			Path: text, RelativeTo: sp.base}
		if under != "" && !strings.HasPrefix(text, "/") {
			// Joined with a plain "/", not filepath.Join: Join cleans, so `dir` + `../../etc`
			// would lose its traversal and containment would compare a string the caller never
			// sent. The resolver downstream cleans once, against a root.
			effect.Path = strings.TrimSuffix(under, "/") + "/" + text
			if strings.HasPrefix(under, "/") {
				effect.RelativeTo = v1.BaseAbsolute
			}
		}
		out = append(out, effect)
	}
	return out
}

// netEffects turns a destination argument into one net effect, and decides whether the call
// carries content OUT or only asks for content back.
func netEffects(tool string, sp spec, input map[string]any, toolHost string) []v1.Effect {
	target := ""
	if sp.urlArg != "" {
		if text, ok := input[sp.urlArg].(string); ok {
			target = strings.TrimSpace(text)
		}
	}
	if target == "" && strings.TrimSpace(toolHost) != "" {
		// The call names nowhere and the operator's file says where this tool goes. The
		// destination is then known, which matters beyond the allowlist check: an effect left
		// Unknown would hold every search for a human who has nothing to decide.
		target = strings.TrimSpace(toolHost)
		if !strings.Contains(target, "://") {
			target = "https://" + target
		}
	}
	if target == "" {
		return []v1.Effect{v1.UnknownEffect(v1.KindNet,
			"this tool reaches the network, this call names no destination and no "+
				"tool_hosts entry says where it goes, so no allowlist can be applied to it")}
	}

	effect := v1.Effect{Kind: v1.KindNet, Certainty: v1.Exact, URL: target, Method: "GET"}
	if verb := method(sp, input); verb != "" {
		effect.Method = verb
	}
	if field, carries := payload(tool, sp, input, target); carries {
		effect.Sends, effect.SendField = true, field
		// A `web_fetch` URL's own query string or path is not a reason to call this a POST. It is
		// still cargo the direction rule must weigh (`field` says so), but the verb asked for was
		// a GET with a query. Relabelled POST, a fetch the owner approved
		// (`policy.askAboutFetchQuery`) would be refused by `fetchArmFor`
		// (internal/server/execute.go) and `broker.Fetch`, which perform GET and HEAD only, for a
		// verb nobody said. The registry search's query is the same: its search, on a GET. Every
		// other payload source still forces POST, because there the mismatch is real: an argument
		// meant as a body, reported as the GET it never was.
		relabel := effect.Method == "GET" &&
			!(tool == fetchToolName &&
				(field == QueryStringSendField || field == PathSendField)) &&
			!(tool == registrySearchToolName && field == QueryStringSendField)
		if relabel {
			// The call is a GET (named or assumed) and something in it is content leaving, so the
			// verb reported is the one that carries a body.
			effect.Method = "POST"
		}
	}
	return []v1.Effect{effect}
}

// method is the HTTP verb this call carries, uppercased, or "".
func method(sp spec, input map[string]any) string {
	if sp.methodArg == "" {
		return ""
	}
	verb, _ := input[sp.methodArg].(string)
	return strings.ToUpper(strings.TrimSpace(verb))
}

// reads are the verbs that ask for something and put nothing in the request.
var reads = map[string]bool{"GET": true, "HEAD": true, "": true}

// payload reports whether this call sends content, and what carried it. There are three sources:
// the schema's own payload arguments; the renderer's body fields; and the URL's own query string,
// part of the request that leaves this machine and as good a place to park a secret as a body.
//
// The path check applies to `web_fetch` only: it is the one net tool whose caller chose the path, so it can carry what a caller
// put there.
func payload(tool string, sp spec, input map[string]any, target string) (string, bool) {
	// A verb that is not a read carries a request body, whatever the arguments look like: a tool
	// whose method the caller chooses could otherwise be pointed at a write while the direction
	// rule saw a plain fetch.
	if verb := method(sp, input); !reads[verb] {
		return "the request body a " + verb + " carries", true
	}
	for _, arg := range sp.payloadArgs {
		if nonEmpty(input[arg]) {
			return arg, true
		}
	}
	// The fields a human is shown as the payload: whatever the approval card renders as the cargo
	// of an outbound call, the direction rule must weigh as cargo, or the card describes a send
	// no rule examined. Read from the renderer (digest.BodyKeys) so the two cannot drift; this
	// catches a tool carrying its cargo in an argument its own schema does not name.
	for _, arg := range digest.BodyKeys {
		if nonEmpty(input[arg]) {
			return arg, true
		}
	}
	if parsed, err := url.Parse(target); err == nil {
		if strings.TrimSpace(parsed.RawQuery) != "" {
			return QueryStringSendField, true
		}
		if (tool == fetchToolName || tool == sourceToolName) && pathCarriesContent(parsed) {
			return PathSendField, true
		}
		// A fragment never leaves the client, so it is deliberately not counted.
	}
	return "", false
}

// pathCarriesContent reports whether a URL's path holds more than a plain document address: a
// percent-decoded segment (`url.Parse` already decodes `.Path`) with whitespace or a control
// character in it, one longer than maxOrdinaryPathSegment, or one shaped like a credential
// (`digest.HasSecretShape`). Structural and secret shapes both count, so an ordinary page path is
// not carded; a short payload shaped like a plain slug or lowercase hex still passes.
func pathCarriesContent(parsed *url.URL) bool {
	for _, segment := range strings.Split(parsed.Path, "/") {
		if segment == "" {
			continue
		}
		if utf8.RuneCountInString(segment) > maxOrdinaryPathSegment {
			return true
		}
		for _, r := range segment {
			if unicode.IsSpace(r) || unicode.IsControl(r) {
				return true
			}
		}
		if digest.HasSecretShape(segment) {
			return true
		}
	}
	return false
}

// execEffects hands the command line on for classification. The shell classifier resolves it into
// the files it writes and whether it can be resolved at all; that lives in `shell` because it is
// a question about a command line, and is attached here so an exec effect is one thing, not two.
func execEffects(sp spec, input map[string]any, cwd string) []v1.Effect {
	raw, present := input[sp.execArg]
	if !present {
		return []v1.Effect{v1.UnknownEffect(v1.KindExec,
			"this is a shell tool and the call carries no "+sp.execArg+" argument, so what "+
				"it would run cannot be read")}
	}
	line, isString := raw.(string)
	if !isString || strings.TrimSpace(line) == "" {
		return []v1.Effect{v1.UnknownEffect(v1.KindExec,
			"the "+sp.execArg+" argument is not a command line this gateway can read")}
	}

	out := []v1.Effect{{Kind: v1.KindExec, Certainty: v1.Exact, Argv: []string{line}, Cwd: cwd}}

	// What the line writes, and whether the parser could tell: `Uncertain` keeps "writes nothing"
	// and "writes somewhere I cannot name" from being the same answer. Both are reported, never
	// one: a line may write a file the parser can name and another it cannot, and returning only
	// the uncertainty would take the resolvable target out of the rails' reach. The rules judge
	// what was resolved; the Unknown holds the rest.
	class := shell.Classify(line, cwd)
	for _, target := range class.Writes {
		out = append(out, v1.Effect{
			Kind: v1.KindFsWrite, Certainty: v1.Exact, Mode: v1.ModeOverwrite,
			Path: target, RelativeTo: v1.BaseAbsolute,
		})
	}
	if class.Uncertain {
		out = append(out, v1.UnknownEffect(v1.KindFsWrite, class.Why))
	}
	return out
}

// unknownTool is the answer for a tool whose schema nobody has written down. It does not scan for
// familiar keys: a hopeful scan fails silently (find nothing, conclude nothing happens, allow),
// so this reports what it does not know and lets the engine ask a human, the posture the shell
// classifier takes when it cannot resolve a target. The arguments' names ride along in the
// reason, never their values (the rule the audit log is built on), so the person is told "an
// unknown tool called with url, body" rather than "an unknown tool".
func unknownTool(tool string, input map[string]any) []v1.Effect {
	names := make([]string, 0, len(input))
	for key := range input {
		names = append(names, key)
	}
	sort.Strings(names)

	why := "no schema describes " + tool + ", so what it touches is not known"
	if len(names) > 0 {
		why += " (its arguments are named " + strings.Join(names, ", ") + ")"
	}
	return []v1.Effect{v1.UnknownEffect(v1.KindNone, why)}
}

func nonEmpty(v any) bool {
	switch t := v.(type) {
	case nil:
		return false
	case string:
		return strings.TrimSpace(t) != ""
	case []any:
		return len(t) > 0
	case map[string]any:
		return len(t) > 0
	default:
		return true
	}
}

// disarmed reports the arguments a call carries that would switch off a containment this gateway
// relies on. The effect is Unknown, not a refusal: the request may be reasonable and this gateway
// is not what is being disabled, but it cannot judge a shell that will not be boxed, because
// every sentence it has about a shell assumes the box. The reason names the argument, since the
// card renders every argument a call holds.
func disarmed(sp spec, input map[string]any) []v1.Effect {
	var out []v1.Effect
	for _, arg := range sp.disarms {
		if !truthy(input[arg]) {
			continue
		}
		out = append(out, v1.UnknownEffect(v1.KindExec,
			"this call sets "+arg+", asking the tool itself to skip whatever safety check "+
				"that argument switches off — this gateway neither runs nor contains that "+
				"shell, so what the call would then do cannot be bounded from here"))
	}
	return out
}

// truthy reports whether an argument is set to something meaning yes. A flag arrives as a
// bool from one caller and as a string from another, and a switch that only counts one
// spelling is a switch somebody turns off with the other.
func truthy(v any) bool {
	switch t := v.(type) {
	case bool:
		return t
	case string:
		switch strings.ToLower(strings.TrimSpace(t)) {
		case "true", "yes", "1", "on":
			return true
		}
		return false
	case float64:
		return t != 0
	default:
		return false
	}
}
