package main

import (
	"context"
	"encoding/json"
	"errors"
	"net/netip"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

// TestRowsAreRefusedAsHostdRefusesThem holds checkRow to the vectors hostd's check_row is held to.
func TestRowsAreRefusedAsHostdRefusesThem(t *testing.T) {
	raw, err := os.ReadFile(filepath.Join("..", "..", "..", "contracts", "proxy-hosts.vectors.json"))
	if err != nil {
		t.Fatal(err)
	}
	var file struct {
		Vectors []struct {
			Scheme, Host string
			Port         int
			Why          *string
		}
	}
	if err := json.Unmarshal(raw, &file); err != nil {
		t.Fatal(err)
	}
	if len(file.Vectors) < 10 {
		t.Fatalf("only %d vectors", len(file.Vectors))
	}
	for _, v := range file.Vectors {
		err := checkRow(row{Scheme: v.Scheme, Host: v.Host, Port: v.Port})
		var r refused
		switch {
		case v.Why == nil && err != nil:
			t.Errorf("%s://%s:%d refused (%v), hostd carries it", v.Scheme, v.Host, v.Port, err)
		case v.Why != nil && (!errors.As(err, &r) || r.why != *v.Why):
			t.Errorf("%s://%s:%d: got %v, want %s", v.Scheme, v.Host, v.Port, err, *v.Why)
		}
	}
}

func resolver(answers map[string][]string) lookupFunc {
	return func(_ context.Context, host string) ([]netip.Addr, error) {
		got, ok := answers[host]
		if !ok {
			return nil, errors.New("no such host")
		}
		var out []netip.Addr
		for _, a := range got {
			out = append(out, netip.MustParseAddr(a))
		}
		return out, nil
	}
}

func owner(t *testing.T, rows ...row) []byte {
	t.Helper()
	raw, err := json.Marshal(map[string]any{"schema_version": 1, "hosts": rows})
	if err != nil {
		t.Fatal(err)
	}
	return raw
}

// TestAPrivateAddressIsAllowedExactlyAndNothingWider: a public name goes on the list by name; the host machine
// and a LAN box get their exact address and port; a name answering loopback, link-local or the proxy's own
// network is refused whole, as is plain http to a public address.
func TestAPrivateAddressIsAllowedExactlyAndNothingWider(t *testing.T) {
	look := resolver(map[string][]string{
		"llm.example.com":    {"203.0.113.9"},
		machine:              {"192.168.65.254"},
		"ollama.lan":         {"192.168.1.20"},
		"sneaky.example.com": {"169.254.169.254"},
		"neighbour.lan":      {"172.30.0.5"},
		"plain.example.com":  {"203.0.113.10"},
	})
	own := []netip.Prefix{netip.MustParsePrefix("172.30.0.0/16")}
	p := planFor(owner(t,
		row{"a", "https", "llm.example.com", 443},
		row{"b", "http", machine, 1234},
		row{"c", "http", "ollama.lan", 11434},
		row{"d", "http", "192.168.1.30", 8000},
		row{"e", "https", "sneaky.example.com", 443},
		row{"f", "http", "neighbour.lan", 80},
		row{"g", "http", "plain.example.com", 80},
		row{"h", "https", "*.example.com", 443},
		row{"i", "https", "unresolved.example.com", 443},
		row{"j", "http", "unresolved-plain.example.com", 80}, // may resolve public later, so it is refused
	), look, own)
	wantDomains := "llm.example.com host.docker.internal ollama.lan 192.168.1.30 unresolved.example.com"
	if got := strings.Join(p.domains, " "); got != wantDomains {
		t.Errorf("domains %q, want %q", got, wantDomains)
	}
	wantAddresses := "192.168.65.254:1234 192.168.1.20:11434 192.168.1.30:8000"
	if got := strings.Join(p.addresses, " "); got != wantAddresses {
		t.Errorf("addresses %q, want %q", got, wantAddresses)
	}
}

func TestTheHostMachineThatDoesNotResolveIsRefused(t *testing.T) {
	p := planFor(owner(t, row{"b", "http", machine, 1234}), resolver(nil), nil)
	if len(p.domains)+len(p.addresses) != 0 {
		t.Errorf("an unresolved host machine was carried: %+v", p)
	}
}

func TestAnUnreadableListCarriesOnlyTheShippedOne(t *testing.T) {
	if p := planFor([]byte("{not json"), resolver(nil), nil); len(p.domains)+len(p.addresses) != 0 {
		t.Errorf("a broken list was carried: %+v", p)
	}
}

const shipped = `version: v1
services: []
default:
  project: hostd
  action: enforce
  allowed_domains:
    - api.openai.com
    - "*.discord.gg"
`

// TestTheMergedACLKeepsTheShippedOneAndAddsTheOwners: the arguments name the merged file and each exact address.
func TestTheMergedACLKeepsTheShippedOneAndAddsTheOwners(t *testing.T) {
	dir := t.TempDir()
	acl := filepath.Join(dir, "acl.shipped.yaml")
	if err := os.WriteFile(acl, []byte(shipped), 0o600); err != nil {
		t.Fatal(err)
	}
	args, err := argsFor([]string{"--config-file", "c.yaml", "--allow-address", "192.168.65.254:11434"}, acl, dir,
		plan{domains: []string{"llm.example.com", "api.openai.com"}, addresses: []string{"192.168.1.20:11434"}})
	if err != nil {
		t.Fatal(err)
	}
	want := "--config-file c.yaml --allow-address 192.168.65.254:11434 --egress-acl-file " + filepath.Join(dir, "acl.yaml") +
		" --allow-address 192.168.1.20:11434"
	if got := strings.Join(args, " "); got != want {
		t.Errorf("args %q, want %q", got, want)
	}
	merged, err := os.ReadFile(filepath.Join(dir, "acl.yaml"))
	if err != nil {
		t.Fatal(err)
	}
	wantACL := strings.Replace(shipped, "  allowed_domains:\n", "  allowed_domains:\n    - \"llm.example.com\"\n", 1)
	if string(merged) != wantACL {
		t.Errorf("merged ACL:\n%s\nwant:\n%s", merged, wantACL)
	}
}

func TestAnACLWithNoDomainListIsAnError(t *testing.T) {
	if _, err := withOwnerDomains("version: v1\n", []string{"a.example"}); err == nil {
		t.Error("an ACL with no allowed_domains was merged")
	}
}
