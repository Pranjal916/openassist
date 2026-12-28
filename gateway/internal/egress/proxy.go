package egress

import (
	"net"
	"net/http"
	"net/url"
	"os"
	"strings"
)

// ProxyEnv names the egress proxy the edge's outbound path (a fetch) goes
// through: smokescreen, which allows by hostname and refuses private addresses. It is read from this
// variable and never from HTTPS_PROXY, so a proxy that nobody declared in compose is still not a
// destination (`TestAProxyNamedByTheEnvironmentIsIgnored`). Unset, a request is dialled directly.
const ProxyEnv = "OPENASSIST_EGRESS_PROXY"

// declaredProxy is the proxy ProxyEnv names, nil when it is unset, and an error when it is set to
// something that is not an http URL: a typo in the one variable that carries the edge's whole
// egress control must stop the request, not send it direct.
func declaredProxy() (*url.URL, error) {
	raw := strings.TrimSpace(os.Getenv(ProxyEnv))
	if raw == "" {
		return nil, nil
	}
	u, err := url.Parse(raw)
	if err != nil || u.Scheme != "http" || u.Hostname() == "" {
		return nil, &url.Error{Op: "parse", URL: ProxyEnv, Err: errNotAProxy}
	}
	return u, nil
}

type notAProxy struct{}

func (notAProxy) Error() string { return ProxyEnv + " must be an http URL with a host" }

var errNotAProxy error = notAProxy{}

// Proxy is `http.Transport.Proxy` for the edge: the declared proxy for every host but one the journey
// admits as private (its stub), which smokescreen would refuse and the pinned dial lets through.
func Proxy(req *http.Request) (*url.URL, error) {
	if JourneyAdmits(req.URL.Hostname()) {
		return nil, nil
	}
	return declaredProxy()
}

// IsProxyAddr reports whether a host:port is the declared proxy's. The dial to it is an address this
// deployment chose, on a network of its own, and not a destination a caller named, so the pinned
// dial's address refusals do not apply to it.
func IsProxyAddr(addr string) bool {
	u, err := declaredProxy()
	if err != nil || u == nil {
		return false
	}
	port := u.Port()
	if port == "" {
		port = "80"
	}
	return strings.EqualFold(addr, net.JoinHostPort(u.Hostname(), port))
}
