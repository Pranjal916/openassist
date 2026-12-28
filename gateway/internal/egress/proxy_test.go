package egress

import (
	"net/http"
	"testing"
)

func request(t *testing.T, url string) *http.Request {
	t.Helper()
	req, err := http.NewRequest(http.MethodGet, url, nil)
	if err != nil {
		t.Fatal(err)
	}
	return req
}

func TestOnlyTheDeclaredProxyIsUsed(t *testing.T) {
	t.Setenv("HTTPS_PROXY", "http://ambient.example:3128")
	t.Setenv("HTTP_PROXY", "http://ambient.example:3128")

	got, err := Proxy(request(t, "https://example.org/"))
	if err != nil || got != nil {
		t.Fatalf("with nothing declared the request is direct, got %v, %v", got, err)
	}

	t.Setenv(ProxyEnv, "http://smokescreen-edge:4750")
	got, err = Proxy(request(t, "https://example.org/"))
	if err != nil || got == nil || got.Host != "smokescreen-edge:4750" {
		t.Fatalf("the declared proxy is used for a public host, got %v, %v", got, err)
	}
}

func TestAJourneyPrivateHostSkipsTheProxy(t *testing.T) {
	t.Setenv(ProxyEnv, "http://smokescreen-edge:4750")
	t.Setenv(JourneyPrivateHostEnv, "stub,finder")
	if got, err := Proxy(request(t, "http://finder/page")); err != nil || got != nil {
		t.Fatalf("smokescreen would refuse the stub's private address, got %v, %v", got, err)
	}
	if got, _ := Proxy(request(t, "http://example.org/")); got == nil {
		t.Fatal("a host that is not the stub still goes through the proxy")
	}
}

func TestAMalformedProxyStopsTheRequestInsteadOfSendingItDirect(t *testing.T) {
	for _, bad := range []string{"smokescreen-edge:4750", "socks5://smokescreen-edge:1080", "http://"} {
		t.Setenv(ProxyEnv, bad)
		if got, err := Proxy(request(t, "https://example.org/")); err == nil {
			t.Errorf("%q was accepted as %v", bad, got)
		}
		if IsProxyAddr("smokescreen-edge:4750") {
			t.Errorf("%q names a proxy address", bad)
		}
	}
}

func TestTheProxyAddressIsRecognisedWithItsDefaultPort(t *testing.T) {
	t.Setenv(ProxyEnv, "http://Smokescreen-Edge:4750")
	if !IsProxyAddr("smokescreen-edge:4750") || IsProxyAddr("smokescreen-edge:4751") || IsProxyAddr("example.org:4750") {
		t.Fatal("only the declared host and port are the proxy's address")
	}
	t.Setenv(ProxyEnv, "http://proxy.internal")
	if !IsProxyAddr("proxy.internal:80") {
		t.Fatal("a URL without a port names port 80")
	}
}
