package main

import (
	"go/parser"
	"go/token"
	"os"
	"os/exec"
	"path/filepath"
	"sort"
	"strings"
	"testing"
)

// THE BROKER IS THE EDGE'S. The sentinel decides and the edge dials; a second importer of the
// package that opens connections would be a second place the sentinel could reach the web from,
// quietly undoing the split. Only cmd/edge may import it, plus the broker itself and the
// outbound package's test-only outboundtest, whose in-process adapter no production file may import.
const brokerPath = modulePath + "internal/broker"

// brokerImporters lists, relative to root and sorted, every Go file under root that imports the
// broker and is not one of the allowed importers.
func brokerImporters(t *testing.T, root string) []string {
	t.Helper()
	var found []string
	err := filepath.WalkDir(root, func(path string, entry os.DirEntry, err error) error {
		if err != nil || entry.IsDir() || !strings.HasSuffix(path, ".go") {
			return err
		}
		rel := filepath.ToSlash(strings.TrimPrefix(path, root+string(filepath.Separator)))
		switch {
		case strings.HasPrefix(rel, "internal/broker/"), strings.HasPrefix(rel, "cmd/edge/"):
			return nil
		case strings.HasPrefix(rel, "internal/outbound/outboundtest/"):
			return nil
		}
		file, perr := parser.ParseFile(token.NewFileSet(), path, nil, parser.ImportsOnly)
		if perr != nil {
			return perr
		}
		for _, spec := range file.Imports {
			if strings.Trim(spec.Path.Value, `"`) == brokerPath {
				found = append(found, rel)
			}
		}
		return nil
	})
	if err != nil {
		t.Fatalf("walking %s: %v", root, err)
	}
	sort.Strings(found)
	return found
}

func TestOnlyTheEdgeImportsTheBroker(t *testing.T) {
	if got := brokerImporters(t, filepath.Join("..", "..")); len(got) > 0 {
		t.Errorf("these files import the broker and are neither cmd/edge nor the broker's own "+
			"adapter: %v", got)
	}
}

// THE NEGATIVE CONTROL: the same scan, run over a tree with a broker import planted in the
// sentinel's server package and in cmd/gateway, finds both. Without it a scan that matched
// nothing would read as a wall that held.
func TestABrokerImportPlantedInTheSentinelIsFound(t *testing.T) {
	root := t.TempDir()
	plant := func(rel string) {
		path := filepath.Join(root, filepath.FromSlash(rel))
		if err := os.MkdirAll(filepath.Dir(path), 0o755); err != nil {
			t.Fatal(err)
		}
		src := "package x\n\nimport _ \"" + brokerPath + "\"\n"
		if err := os.WriteFile(path, []byte(src), 0o644); err != nil {
			t.Fatal(err)
		}
	}
	plant("internal/server/planted.go")
	plant("cmd/gateway/planted.go")
	plant("cmd/edge/allowed.go") // the edge's own import must not be flagged
	got := brokerImporters(t, root)
	want := []string{"cmd/gateway/planted.go", "internal/server/planted.go"}
	if strings.Join(got, ",") != strings.Join(want, ",") {
		t.Errorf("planted imports: found %v, want exactly %v", got, want)
	}
}

// deps lists the packages a main package links, by the toolchain's own account.
func deps(t *testing.T, pkg string) string {
	t.Helper()
	cmd := exec.Command("go", "list", "-deps", pkg)
	cmd.Dir = filepath.Join("..", "..")
	out, err := cmd.CombinedOutput()
	if err != nil {
		t.Fatalf("go list -deps %s: %v\n%s", pkg, err, out)
	}
	return string(out)
}

// THE SENTINEL BINARY LINKS NO BROKER, transitively: a direct-import scan cannot see it come in
// through a helper package. The controls are the same query run on the edge, which does link it,
// and on the test adapter, which is exactly what a planted wiring of it into production would
// pull in.
func TestTheSentinelBinaryLinksNoBroker(t *testing.T) {
	if got := deps(t, "./cmd/gateway"); strings.Contains(got, brokerPath) {
		t.Errorf("cmd/gateway links the broker; the sentinel must not be able to dial the web")
	}
	if !strings.Contains(deps(t, "./cmd/edge"), brokerPath) {
		t.Errorf("control: cmd/edge does not link the broker, so this query cannot see it")
	}
	if !strings.Contains(deps(t, "./internal/outbound/outboundtest"), brokerPath) {
		t.Errorf("control: the in-process adapter does not link the broker, so a planted " +
			"wiring of it would not be seen")
	}
}
