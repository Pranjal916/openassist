package policy

import (
	"encoding/json"
	"strings"
	"testing"
)

func TestServicesBlockParsesAndGrantsExactRoutesAndPrefixes(t *testing.T) {
	g, err := ParseServices(json.RawMessage(`{"sentinel":{"a":["/reload","/turns/"],"b":["/healthz"]}}`))
	if err != nil {
		t.Fatal(err)
	}
	for _, c := range []struct {
		caller, path string
		want         bool
	}{
		{"a", "/reload", true}, {"a", "/turns/begin", true}, {"a", "/turns", false},
		{"a", "/reloaded", false}, {"b", "/reload", false}, {"b", "/healthz", true},
		{"nobody", "/healthz", false},
	} {
		if got := g.Allows(c.caller, c.path); got != c.want {
			t.Errorf("Allows(%q, %q) = %v, want %v", c.caller, c.path, got, c.want)
		}
	}
}

func TestServicesBlockRefusesWhatIsNotARouteNamingTheKey(t *testing.T) {
	for body, key := range map[string]string{
		`{"sentinel":{"a":[]}}`:                    "services.sentinel.a",
		`{"sentinel":{"a":["reload"]}}`:            "services.sentinel.a",
		`{"sentinel":{"a":["/x/../y"]}}`:           "services.sentinel.a",
		`{"sentinel":{"a":["/x","/x"]}}`:           "services.sentinel.a",
		`{"sentinel":{"a":["/x?y=1"]}}`:            "services.sentinel.a",
		`{"sentinel":{"a":["/x"]},"vault":["/x"]}`: "services.vault",
		`{"sentinel":["/x"]}`:                      "services.sentinel",
		`{"sentinel":{"a":["/x"]},"other":null}`:   "services.other",
	} {
		_, err := ParseServices(json.RawMessage(body))
		if err == nil || !strings.Contains(err.Error(), key) {
			t.Errorf("%s: %v, want a refusal naming %s", body, err, key)
		}
	}
	if g, err := ParseServices(nil); g != nil || err != nil {
		t.Errorf("an absent block: %v, %v, want nil, nil", g, err)
	}
}

func TestTheVaultsBlockRidesBesideTheSentinelsWithoutChangingIt(t *testing.T) {
	g, err := ParseServices(json.RawMessage(`{"sentinel":{"a":["/x"]},"vault":{"a":["/y"],"tcp":{"h":["/z"]}}}`))
	if err != nil {
		t.Fatal(err)
	}
	if !g.Allows("a", "/x") || g.Allows("a", "/y") || g.Allows("h", "/z") {
		t.Errorf("the vault's grants leaked into the sentinel's: %v", g)
	}
}

func TestShippedPolicyCarriesTheServicesBlock(t *testing.T) {
	t.Setenv("OPENASSIST_DATA_DIR", t.TempDir())
	p, err := LoadPolicy("../../../config/policy.json")
	if err != nil {
		t.Fatal(err)
	}
	if !p.ServiceGrants.Allows("console", "/turns/begin") || p.ServiceGrants.Allows("vault", "/turns/begin") {
		t.Errorf("the shipped grants: %v", p.ServiceGrants)
	}
}

func TestDiffersNamesTheFirstChangedCaller(t *testing.T) {
	a := ServiceGrants{"x": {"/a"}, "y": {"/b", "/c"}}
	if k := a.Differs(ServiceGrants{"x": {"/a"}, "y": {"/c", "/b"}}); k != "" {
		t.Errorf("same grants in another order differ at %q", k)
	}
	if k := a.Differs(ServiceGrants{"x": {"/a"}, "y": {"/b"}}); k != "services.sentinel.y" {
		t.Errorf("got %q", k)
	}
	if k := a.Differs(nil); k != "services.sentinel" {
		t.Errorf("got %q", k)
	}
}
