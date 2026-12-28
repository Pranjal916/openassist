package policy

import (
	"fmt"
	"net/url"
	"regexp"
	"regexp/syntax"
	"strings"
	"unicode"

	"openassist/gateway/internal/egress"
)

// A job principal's own outbound call. `jobs.<name>.outbound` lists the network calls that
// job's principal, and no other caller, may make: a tool name and the one HTTP verb it may
// use. The host is `tool_hosts.<tool>`, the operator's file, so a job row cannot name a place
// of its own. There are two kinds: `jobs.verify-chain.outbound = [{"tool": "ntfy_post", "method": "POST"}]`, the
// audit-chain alert, which takes one topic segment; and a read that names the path it may take (`Path`), the install
// job's GETs to the plugin registry (`registry_get`, one server's record; `registry_search`, the listing searched by name,
// whose row also names the one query it may carry), performed by the edge and answered with the body.
//
// It is decided on the capability's own principal, set by the sentinel from the capability
// store and never from the request, because the global allow list would grant the tool
// to every caller. There is no approval card:
// the verb, host, path and query are fixed shapes, so a call outside them is a deny. It is not
// a model tool, and it takes no taint (the body is the job's own finding).

// JobEgress is one outbound call a job's principal may make.
type JobEgress struct {
	Tool   string `json:"tool"`
	Method string `json:"method"`
	// Path, when set, is the whole escaped path the call may take, a pattern anchored at both ends.
	// It names characters and never "any", and it is for a GET: a path that may say what a request carries has no place on a write.
	// Absent, the call takes one topic segment, as an ntfy topic is.
	Path string `json:"path,omitempty"`
	// Query, when set, is the whole raw query the call must carry, held to Path's rules: anchored at both ends, a class names only
	// letters, digits and - . _ ~ %, so a value can never hold a literal & or = and start a parameter of its own. It is for a row
	// that names its Path. Absent, the call carries no query at all.
	Query string `json:"query,omitempty"`
	// pattern and query are Path and Query compiled once, when the policy loads (`validateJobEgress`); a row that never loaded has
	// none and admits no path and no query.
	pattern *regexp.Regexp
	query   *regexp.Regexp
}

// topicPath is the one path a job egress call may take: a single segment, as ntfy topics are.
var topicPath = regexp.MustCompile(`^/[A-Za-z0-9_-]+$`)

func (p *Policy) validateJobEgress(name string, job Job) error {
	for i, e := range job.Outbound {
		at := fmt.Sprintf("jobs.%s.outbound[%d]", name, i)
		if e.Tool == "" || p.ToolHosts[e.Tool] == "" {
			return fmt.Errorf("%s.tool %q must have a tool_hosts entry naming its host", at, e.Tool)
		}
		if e.Method != "POST" && e.Method != "PUT" && e.Method != "GET" {
			return fmt.Errorf("%s.method must be GET, POST or PUT, got %q", at, e.Method)
		}
		pattern, err := validatePath(at, e)
		if err != nil {
			return err
		}
		query, err := validateQuery(at, e)
		if err != nil {
			return err
		}
		// the slice is the policy's own: a job is copied by value, its rows are not
		job.Outbound[i].pattern, job.Outbound[i].query = pattern, query
		if def := p.Scopes[job.Scope]; !contains(def.Tools, e.Tool) {
			return fmt.Errorf("%s.tool %q must be listed by scope %q, which the job holds", at, e.Tool, job.Scope)
		}
		if contains(p.Allow, e.Tool) {
			return fmt.Errorf("%s.tool %q is on the global allow list, which would grant it to every caller", at, e.Tool)
		}
	}
	return nil
}

// maxJobPathLen bounds a path pattern: it is a line of the owner's file, not a program.
const maxJobPathLen = 256

func validatePath(at string, e JobEgress) (*regexp.Regexp, error) {
	if e.Path == "" {
		return nil, nil
	}
	switch {
	case e.Method != "GET":
		return nil, fmt.Errorf("%s.path is for a GET, and the method is %q", at, e.Method)
	case len(e.Path) > maxJobPathLen || !strings.HasPrefix(e.Path, "^/") || !strings.HasSuffix(e.Path, "$"):
		return nil, fmt.Errorf("%s.path must be a pattern of at most %d characters that starts with ^/ and ends with $", at, maxJobPathLen)
	case strings.Contains(e.Path, "|"):
		return nil, fmt.Errorf("%s.path names the characters it admits: no alternation", at)
	}
	return narrow(at+".path", e.Path)
}

// validateQuery holds a row's query pattern to the path's rules. The pattern's own literals may be `=` and `&` (`search=...&limit=...`);
// its classes may not, so a value it admits is one value, whatever was typed into it.
func validateQuery(at string, e JobEgress) (*regexp.Regexp, error) {
	if e.Query == "" {
		return nil, nil
	}
	switch {
	case e.Path == "":
		return nil, fmt.Errorf("%s.query is for a row that names its path", at)
	case len(e.Query) > maxJobPathLen || !strings.HasPrefix(e.Query, "^") || !strings.HasSuffix(e.Query, "$"):
		return nil, fmt.Errorf("%s.query must be a pattern of at most %d characters that starts with ^ and ends with $", at, maxJobPathLen)
	case strings.Contains(e.Query, "|"):
		return nil, fmt.Errorf("%s.query names the characters it admits: no alternation", at)
	}
	return narrow(at+".query", e.Query)
}

// narrow compiles a pattern that names the characters it admits (`wide`), or says why it does not.
func narrow(at, pattern string) (*regexp.Regexp, error) {
	parsed, err := syntax.Parse(pattern, syntax.Perl)
	if err != nil {
		return nil, fmt.Errorf("%s is not a pattern: %v", at, err)
	}
	if wide(parsed) {
		return nil, fmt.Errorf("%s names the characters it admits: a class holds only letters, digits and - . _ ~ %%, so no dot, no negated "+
			"class, no \\S, \\W or \\D, none with a / ? or #, and no case-insensitive k or s (which also admits two letters beyond ASCII)", at)
	}
	re, err := regexp.Compile(pattern)
	if err != nil {
		return nil, fmt.Errorf("%s is not a pattern: %v", at, err)
	}
	return re, nil
}

// unescaped is whether a rune is one a class of a path pattern may hold: what an unreserved path character is (letters, digits, - . _ ~) and
// the % of an escape. It is not /, ? or #, which would let one class span a segment or start a query, whatever else it holds.
func unescaped(r rune) bool {
	return r >= 'a' && r <= 'z' || r >= 'A' && r <= 'Z' || r >= '0' && r <= '9' || strings.ContainsRune("-._~%", r)
}

// wide is whether a pattern can match more than it names: a dot, or a class holding a rune that is not `unescaped` (a negated class, \S, \W and
// \D, a range across the reserved characters, a case-insensitive k or s, which folds to U+212A and U+017F). A pattern that names its
// characters has none, however it spells a run of them.
func wide(re *syntax.Regexp) bool {
	switch re.Op {
	case syntax.OpAnyChar, syntax.OpAnyCharNotNL:
		return true
	case syntax.OpCharClass:
		for i := 0; i < len(re.Rune); i += 2 {
			if re.Rune[i+1] > unicode.MaxASCII {
				return true
			}
			for r := re.Rune[i]; r <= re.Rune[i+1]; r++ {
				if !unescaped(r) {
					return true
				}
			}
		}
	}
	for _, sub := range re.Sub {
		if wide(sub) {
			return true
		}
	}
	return false
}

// pathAllowed is whether the call's escaped path is one the row admits.
func (e JobEgress) pathAllowed(escaped string) bool {
	if e.Path == "" {
		return topicPath.MatchString(escaped) && CanonicalPath(escaped)
	}
	return e.pattern != nil && e.pattern.MatchString(escaped)
}

// queryAllowed is whether the call's raw query is the one the row admits: none at all, not even a bare `?`, for a row that names no query.
func (e JobEgress) queryAllowed(raw string, forced bool) bool {
	if e.Query == "" {
		return raw == "" && !forced
	}
	return e.query != nil && e.query.MatchString(raw)
}

func (p *Policy) isJobEgressTool(tool string) bool {
	for _, job := range p.Jobs {
		for _, e := range job.Outbound {
			if e.Tool == tool {
				return true
			}
		}
	}
	return false
}

// jobEgressDecision decides a call to a tool some job lists. It always decides: an allow only for the
// listed principal, with the listed verb, to the declared host over https, on the one path shape its row
// admits (a topic segment unless the row names a pattern) and with no query unless the row names the one it may carry; every other call is refused naming what was wrong. Refusals reuse existing rule ids (tool-not-allowed for a
// caller without the grant, egress-not-allowlisted for a destination or verb outside it).
func (p *Policy) jobEgressDecision(c ToolCall) Decision {
	var row *JobEgress
	if name, isJob := strings.CutPrefix(c.Principal, JobPrincipalPrefix); isJob {
		if job, ok := p.Jobs[name]; ok && c.Scope == job.Scope {
			for i := range job.Outbound {
				if job.Outbound[i].Tool == c.Tool {
					row = &job.Outbound[i]
				}
			}
		}
	}
	if row == nil {
		who := c.Principal
		if who == "" {
			who = "a caller that presented no job capability"
		}
		return Decision{Decision: DecisionDeny, Rule: RuleToolNotAllowed, Reason: fmt.Sprintf(
			"tool %q is granted to the job principal whose row in config/policy.json lists it, and %s "+
				"is not that principal. The grant is not on the global allow list.", c.Tool, who)}
	}
	where := "/<topic>"
	if row.Path != "" {
		where = " on a path of one shape"
	}
	if row.Query != "" {
		where = " on a path and a query of one shape each"
	}
	refuse := func(why string) Decision {
		return Decision{Decision: DecisionDeny, Rule: RuleEgressNotAllowlisted,
			Reason: fmt.Sprintf("%s may call %q only as %s to https://%s%s: %s", c.Principal, c.Tool,
				row.Method, p.ToolHosts[c.Tool], where, why)}
	}
	if !contains(c.DeclaredTools, c.Tool) {
		return Decision{Decision: DecisionDeny, Rule: RuleToolNotDeclared, Reason: fmt.Sprintf(
			"%q is a job's own call and must be declared by the ask (declared_tools); this ask declared %v",
			c.Tool, c.DeclaredTools)}
	}
	verb, _ := c.ToolInput["method"].(string)
	if !strings.EqualFold(strings.TrimSpace(verb), row.Method) {
		return refuse(fmt.Sprintf("the call asked for method %q", verb))
	}
	raw, _ := c.ToolInput["url"].(string)
	u, err := url.Parse(raw)
	if err != nil || u.Scheme != "https" || u.User != nil || u.Fragment != "" || (u.Port() != "" && u.Port() != "443") {
		return refuse(fmt.Sprintf("the url %q is not plain https on the declared host", raw))
	}
	if egress.HostOf(raw) != p.ToolHosts[c.Tool] {
		return refuse(fmt.Sprintf("the host %q is not the declared one", egress.HostOf(raw)))
	}
	if !row.pathAllowed(u.EscapedPath()) {
		return refuse(fmt.Sprintf("the path %q is not one this job's row admits", u.EscapedPath()))
	}
	if !row.queryAllowed(u.RawQuery, u.ForceQuery) {
		return refuse(fmt.Sprintf("the query %q is not one this job's row admits", u.RawQuery))
	}
	asked := u.EscapedPath()
	if u.RawQuery != "" {
		asked += "?" + u.RawQuery
	}
	return Decision{Decision: DecisionAllow, Rule: RuleAllowed, Mutating: row.Method != "GET",
		Reason: fmt.Sprintf("%s holds the grant for %q: %s https://%s%s", c.Principal, c.Tool, row.Method,
			p.ToolHosts[c.Tool], asked)}
}

// CanonicalPath reports whether a request path is in the one form a prefix can be matched
// against: no empty or dot segment, no backslash, query, fragment, semicolon (a path parameter some servers strip before they
// normalize, so /v1/..;/x is /x to them), control character or percent-escape. A path with an escape could mean a different path to the server than it does to
// a prefix match, so it is refused rather than decoded.
func CanonicalPath(p string) bool {
	if p == "" || p[0] != '/' {
		return false
	}
	for i := 0; i < len(p); i++ {
		switch c := p[i]; {
		case c <= 0x20, c >= 0x7f, c == '\\', c == '?', c == '#', c == '%', c == ';':
			return false
		}
	}
	segs := strings.Split(p[1:], "/")
	for i, seg := range segs {
		if seg == "." || seg == ".." || (seg == "" && i != len(segs)-1) {
			return false
		}
	}
	return true
}
