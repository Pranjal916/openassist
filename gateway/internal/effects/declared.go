package effects

import (
	"fmt"
	"maps"
	"slices"
	"strings"

	v1 "openassist/gateway/api/v1"
)

// Declarations is what a connector's manifest says its tools do, keyed by the wire name the
// gateway polices (`mcp__<server>__<tool>`).
//
// It is the answer for a tool we did not write: a third-party server invents its own argument
// schema, so no key list can read its destination, but its manifest declares `declared_tools` and
// `declared_egress`, a human reviews that at admission and it is pinned by content hash. A server
// that declares nothing gets nothing here, and its tools are Unknown, which holds: a schema
// nobody wrote is not a guarantee that nothing happens.
type Declarations map[string]Declaration

// Declaration is one third-party tool's manifest entry: what it does, and what arguments it
// takes. The arguments are why this is a struct: without them the unclaimed sweep could not run
// on any third-party tool, and a server naming its destination under a key nobody listed would
// give containment nothing to check. They are reviewed at admission and pinned by the same
// content hash as the rest.
type Declaration struct {
	Effect v1.Effect
	// Args is every argument this tool takes. Required of any manifest that declares tools: an
	// empty list means "takes none", and a missing one is refused at load rather than treated as
	// "sweep nothing", because an opt-out a manifest can reach by omission is not a rail.
	Args []string
	// Direction is what the tool does with its host: DirectionRead, DirectionWrite, DirectionSend
	// or empty for a tool that said nothing. Empty is the tool this gateway cannot weigh, so it
	// keeps `Sends: true` and the direction rule refuses it. Only Direct sets it.
	Direction string
	// Values is, per argument, what the tool's pinned schema publishes as that argument's default or enum
	// (policy/declared_values.go says what they buy). Only DeclareValues sets it.
	Values map[string]Published
}

// Published is the constants one argument's pinned schema gives: its default and the members of its enum. A string is kept as text, never blank;
// a number or a boolean as the text JSON writes for it (`10`, `0.5`, `false`). They are kept apart, so the string "25" is not the number 25.
type Published struct{ Strings, Scalars []string }

// The directions a tool may be given: `read` carries no payload, `write` changes something, and `send` carries content to the
// tool's host.
const (
	DirectionRead  = "read"
	DirectionWrite = "write"
	DirectionSend  = "send"
)

// WireName is how a connector's tool is spelled once the host has namespaced it. One place,
// because the gateway, the admission gate and the allow list must all spell it identically, and a
// mismatch is a rule that silently applies to nothing.
func WireName(server, tool string) string { return "mcp__" + server + "__" + tool }

// SplitWireName is WireName read backwards: the server and the tool, or ok false for a name that is not an MCP
// tool's. A server's name has no underscore (internal/mcpname), so the first "__" after the prefix ends it even
// when the tool's own name holds one. A prefix with no "__" after it is a server and no tool.
func SplitWireName(name string) (server, tool string, ok bool) {
	rest, found := strings.CutPrefix(name, "mcp__")
	if !found {
		return "", "", false
	}
	server, tool, _ = strings.Cut(rest, "__")
	return server, tool, true
}

// DeclareConnector turns one manifest into declarations for the tools it offers. Egress is per
// server, the grain a manifest declares. A server declaring no egress gets KindNone. A server
// declaring hosts gets one net effect per tool naming the first of them: enough for the allowlist
// to bite, and honest about being a declaration rather than an observation, which is why a
// declared host that is not allowlisted is refused at load.
func DeclareConnector(server string, tools []string, egress []string,
	arguments map[string][]string) Declarations {
	out := Declarations{}
	var destination string
	for _, host := range egress {
		if h := strings.TrimSpace(host); h != "" {
			destination = h
			break
		}
	}
	for _, tool := range tools {
		name := strings.TrimSpace(tool)
		if name == "" {
			continue
		}
		if destination == "" {
			out[WireName(server, name)] = Declaration{
				Effect: v1.NoEffect(), Args: arguments[name]}
			continue
		}
		out[WireName(server, name)] = Declaration{Args: arguments[name], Effect: v1.Effect{
			Kind: v1.KindNet, Certainty: v1.Exact,
			URL: "https://" + destination,
			// It sends, because nobody here can say it does not. A plugin names the arguments a
			// tool takes but not which of them carries what, so there is none to weigh. Left
			// false, the direction rule would be unreachable for the class of tool this design
			// trusts least: a connector naming an allowlisted host could carry a brain's notes to
			// it with no rule asking. So the host must be one content may go to, not only one we
			// may fetch from; a tool is a read only when its plugin's spec says so (Direct), and a
			// send only ever as the owner's Allow or a card (policy.postureYields).
			Method: "POST", Sends: true,
			SendField: "arguments this gateway cannot read",
		}}
	}
	return out
}

// Direct applies directions to the declarations DeclareConnector built: the one place a tool stops being counted as a send
// because its direction said so.
//
// A `read` tool carries no payload, so its net effect stops sending and the direction rule has nothing to refuse (its host must
// still be allowlisted, which the loader checks). Its method stays POST because the declared effect is the plugin's own call and
// not a GET this gateway could make itself: the execute door picks the fetch arm from the method, and a GET here would have the
// gateway fetch the bare host for a tool it never performs. A tool of a plugin with no host has no effect to narrow, and its
// direction is only recorded. `write` and `send` leave the effect as it is. A tool the map leaves out is untouched. Every other
// entry is refused by name: a direction for a tool the plugin does not offer is a claim about nothing, and an unknown word
// could be read as either.
func (d Declarations) Direct(server string, directions map[string]string) error {
	for _, tool := range slices.Sorted(maps.Keys(directions)) {
		direction := directions[tool]
		wire := WireName(server, tool)
		declaration, offered := d[wire]
		switch {
		case !offered:
			return fmt.Errorf("a direction names %q, which %s does not declare", tool, server)
		case direction != DirectionRead && direction != DirectionWrite && direction != DirectionSend:
			return fmt.Errorf("%s.%s is %q: a tool reads, writes or sends, and nothing else is a direction",
				server, tool, direction)
		}
		declaration.Direction = direction
		if direction == DirectionRead {
			declaration.Effect.Sends, declaration.Effect.SendField = false, ""
		}
		d[wire] = declaration
	}
	return nil
}

// DeclareValues applies what a plugin's schemas publish for their arguments to the declarations DeclareConnector built for it. Each
// entry is refused by name unless it is a claim about something: a tool the plugin offers, an argument that tool takes, and at least one
// constant, since an empty or blank value matches nothing a call sends.
func (d Declarations) DeclareValues(server string, values map[string]map[string]Published) error {
	for _, tool := range slices.Sorted(maps.Keys(values)) {
		declaration, offered := d[WireName(server, tool)]
		if !offered {
			return fmt.Errorf("published values name %q, which %s does not declare", tool, server)
		}
		for _, arg := range slices.Sorted(maps.Keys(values[tool])) {
			published := values[tool][arg]
			switch {
			case !slices.Contains(declaration.Args, arg):
				return fmt.Errorf("published values of %s name %q, which that tool does not take", tool, arg)
			case len(published.Strings)+len(published.Scalars) == 0 ||
				slices.ContainsFunc(published.Strings, func(v string) bool { return strings.TrimSpace(v) == "" }):
				return fmt.Errorf("published values of %s.%s must list at least one non-blank string, number or boolean", tool, arg)
			}
			if declaration.Values == nil {
				declaration.Values = map[string]Published{}
			}
			declaration.Values[arg] = Published{Strings: slices.Clone(published.Strings), Scalars: slices.Clone(published.Scalars)}
		}
		d[WireName(server, tool)] = declaration
	}
	return nil
}

// Merge folds one connector's declarations into a set, reporting a tool declared twice. Two
// servers offering the same wire name would make one rule silently decide for the other's tool.
func (d Declarations) Merge(other Declarations) (conflict string) {
	for name, declaration := range other {
		if _, clash := d[name]; clash {
			return name
		}
		d[name] = declaration
	}
	return ""
}
