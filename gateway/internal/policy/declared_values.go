package policy

import (
	"slices"

	"openassist/gateway/internal/effects"
)

// A DECLARED VALUE IS THE PLUGIN'S OWN CONSTANT, NOT FREE TEXT (rt-42). Once a second plugin has answered,
// every string, number and boolean a plugin tool sends is a card unless the owner said it or the called plugin returned it
// (foreignOutbound). An argument set to the default or an enum member its tool's vetted schema publishes is neither, and also
// nobody's choice: the plugin wrote that constant, so it tells the plugin nothing it did not write. The loader reads them from
// the pinned `inputSchema` (`publishedValues`, pluginfile.go), so `read_message`'s `format: "full"` and a search's `page_size: 10`
// no longer card in a mixed session.
//
// WHAT IT NARROWS. Only a TOP-LEVEL argument equal, byte for byte, to a constant published for THAT argument of THAT tool, and of the
// same type: the string "25" is not the number 25. The same word or number in another argument, a value inside an object or an
// array, a null, an argument with no list, and any number nobody published are as before, and so are the irreversible hold and the
// egress rules, which this rule never asked. No number is exempt by its size: five digits are an amount, a PIN, a zip or a year.

// askedPluginStrings is pluginStrings less the top-level arguments set to a constant the tool's schema publishes for them.
func (p *Policy) askedPluginStrings(c ToolCall) []string {
	values := p.Declared[c.Tool].Values
	if len(values) == 0 {
		return pluginStrings(c)
	}
	rest := make(map[string]any, len(c.ToolInput))
	for arg, v := range c.ToolInput {
		if publishes(values[arg], v) {
			continue
		}
		rest[arg] = v
	}
	c.ToolInput = rest
	return pluginStrings(c)
}

// publishes reports whether v is one of the constants an argument's schema publishes: a string as written, a number or a boolean as the text
// it is on the wire (scalarText, which is how the loader spelled the published ones).
func publishes(published effects.Published, v any) bool {
	switch v := v.(type) {
	case string:
		return slices.Contains(published.Strings, v)
	case nil, map[string]any, []any:
		return false
	default:
		return slices.Contains(published.Scalars, scalarText(v))
	}
}
