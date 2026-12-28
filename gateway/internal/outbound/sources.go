package outbound

import (
	"fmt"
	"net/url"
	"slices"
	"strings"
)

// SourceHosts are the only hosts a `fetch_source` download may reach, by exact name: GitHub's tarball host, PyPI's JSON API and its file
// host, and the npm registry. None of them takes a write on these routes, and the download is a GET with no query, so what leaves is the path.
//
// THIS IS THE SOURCE ACL. The edge's smokescreen admits every public host for `web_fetch` (config/smokescreen/edge.acl.yaml), and smokescreen
// names a caller by instance, not by request, so a narrower list there would need a third instance. It is held here instead, on both
// sides of the edge wire: the sentinel refuses to dispatch a source fetch to any other host (server.fetchArmFor), and the edge refuses one it
// is handed (cmd/edge), on the first URL and on every redirect.
var SourceHosts = []string{"codeload.github.com", "pypi.org", "files.pythonhosted.org", "registry.npmjs.org"}

// SourceURLAllowed says why a URL is not one a source download may fetch, or nil: https, an exact host from SourceHosts on the default port,
// no login, no query string and no fragment.
func SourceURLAllowed(raw string) error {
	u, err := url.Parse(raw)
	if err != nil {
		return fmt.Errorf("a source download needs a url it can read: %v", err)
	}
	switch {
	case u.Scheme != "https":
		return fmt.Errorf("a source download is https only, and this url is %q", u.Scheme)
	case u.User != nil:
		return fmt.Errorf("a source download carries no login")
	case u.Port() != "" && u.Port() != "443":
		return fmt.Errorf("a source download uses the default port")
	case u.RawQuery != "" || u.ForceQuery || u.Fragment != "":
		return fmt.Errorf("a source download carries no query string")
	case !slices.Contains(SourceHosts, strings.ToLower(u.Hostname())):
		return fmt.Errorf("a source download reaches only %s, and %q is not one of them", strings.Join(SourceHosts, ", "), u.Hostname())
	}
	return nil
}
