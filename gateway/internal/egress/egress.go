// Package egress answers which host a tool call would reach, and whether the machine's
// allowlist admits it.
//
// It never parses a shell command for a URL. Quoting, expansion and redirection all defeat a
// naive scan, so a parser here would be a false sense of security; what actually stops a
// shell reaching the network is `shell-network-has-a-tool` on a bare host — there is no OS
// sandbox there — and the cell's routeless network in the container lane. Both are properties
// of the rule or the process rather than of the folder, and therefore not ones the model can
// choose.
package egress

import (
	"net/url"
	"strings"
)

// ExtractHost pulls a destination host out of a tool call's input, reading the explicit keys
// "url", "URL" and "host".
//
// It is kept for the AUDIT LINE, which records the host a decision was about. The rules
// themselves no longer call it: a tool's destination comes from its declared effect, so a
// tool naming its target anything else is read correctly instead of not at all.
func ExtractHost(toolInput map[string]any) (host string, found bool) {
	for _, key := range []string{"url", "URL", "host"} {
		v, ok := toolInput[key]
		if !ok {
			continue
		}
		s, ok := v.(string)
		if !ok || s == "" {
			continue
		}
		if h := hostFromString(s); h != "" {
			return h, true
		}
	}
	return "", false
}

// ContentKeys are field names a payload commonly travels in, kept as a superset of
// digest.BodyKeys and pinned to it by a test: if the approval card renders a field AS the
// body of an outbound call, the direction rule has to treat it as one.
//
// The direction rule reads a call's declared effect rather than this list. It survives
// because the lockstep with the renderer is worth holding on its own.
var ContentKeys = []string{"body", "data", "json", "payload", "content", "prompt", "text",
	"input", "message", "html", "query"}

// CarriesContent reports whether a tool call would send a payload rather than only ask for
// one, and names the field it found. An empty string, an empty list and an empty object are
// not content: a tool that always sends the key and sometimes fills it must not be refused
// for the shape of its schema.
func CarriesContent(toolInput map[string]any) (key string, found bool) {
	for _, k := range ContentKeys {
		v, ok := toolInput[k]
		if !ok || v == nil {
			continue
		}
		switch t := v.(type) {
		case string:
			if strings.TrimSpace(t) != "" {
				return k, true
			}
		case []any:
			if len(t) > 0 {
				return k, true
			}
		case map[string]any:
			if len(t) > 0 {
				return k, true
			}
		default:
			return k, true
		}
	}
	return "", false
}

// HostOf extracts a lowercase, port-stripped host from a URL or a bare host string, or ""
// when the string names no host this package can read. It is the one parser: a second
// spelling of "which host is this" is how two rails come to disagree about one call.
func HostOf(s string) string { return hostFromString(s) }

// hostFromString extracts a lowercase, port-stripped host from a string that is
// either a full URL (with scheme) or a bare host, optionally with a port and/or a
// trailing path. Genuinely malformed input (url.Parse errors, e.g. an unterminated
// "[" in an IPv6 literal) yields "" — we report no host found rather than guess at
// a fragment of a broken string, which could mis-extract something that looks like
// a safe host but isn't.
func hostFromString(s string) string {
	u, err := url.Parse(s)
	if err != nil {
		return ""
	}
	if h := u.Hostname(); h != "" {
		return strings.ToLower(h)
	}
	// Parsed cleanly but with no Host component — this is a bare host (and/or
	// path), not a URL with a scheme (e.g. "example.com", "example.com:9090",
	// "example.com/path"). paths.Extract the host part by hand.
	h := s
	if i := strings.IndexAny(h, "/?#"); i >= 0 {
		h = h[:i]
	}
	h = stripPort(h)
	return strings.ToLower(h)
}

// trimRootDot drops one trailing dot, and never the leading one an allowlist suffix entry
// depends on: ".github.com" must stay a suffix pattern, and "." alone is not a host.
func trimRootDot(h string) string {
	if len(h) > 1 && strings.HasSuffix(h, ".") {
		return h[:len(h)-1]
	}
	return h
}

// stripPort removes a trailing ":port" from a host, handling bracketed IPv6 literals
// ("[::1]:8080" -> "[::1]").
//
// An UNBRACKETED IPv6 literal is left alone rather than butchered. "::1" has no port to
// strip, and taking everything before the last colon hands back ":" — which fails every
// allowlist comparison, so it errs safe, but it errs safe by accident and produces a refusal
// reason nobody can read.
func stripPort(h string) string {
	if strings.HasPrefix(h, "[") {
		if i := strings.Index(h, "]"); i >= 0 {
			return h[:i+1]
		}
		return h
	}
	if strings.Count(h, ":") > 1 {
		return h
	}
	if i := strings.LastIndex(h, ":"); i >= 0 {
		return h[:i]
	}
	return h
}

// HostAllowed reports whether host is permitted by an egress allowlist. Comparison
// is case-insensitive, port is stripped, and a ROOT-ANCHORED trailing dot is dropped from
// both sides. An allowlist entry beginning with "." is a suffix match (".github.com"
// matches "api.github.com" but not "github.com" itself); anything else must match exactly.
// An empty allowlist denies every host.
//
// THE TRAILING DOT IS NOT COSMETIC. `api.anthropic.com.` is the fully qualified spelling of
// `api.anthropic.com` and resolves identically, but `url.Hostname()` preserves it, so a
// string comparison sees two different hosts — and a host that matches no entry is a host
// that passes no check. Normalised HERE rather than at each caller: a normalisation applied
// at two of three sites is the same defect with more steps.
func HostAllowed(host string, allowlist []string) bool {
	host = trimRootDot(stripPort(strings.ToLower(host)))
	for _, entry := range allowlist {
		e := trimRootDot(strings.ToLower(entry))
		if strings.HasPrefix(e, ".") {
			if strings.HasSuffix(host, e) {
				return true
			}
			continue
		}
		if host == e {
			return true
		}
	}
	return false
}
