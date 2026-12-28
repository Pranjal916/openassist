package broker

import (
	"go/ast"
	"go/parser"
	"go/token"
	"path/filepath"
	"strconv"
	"strings"
	"testing"

	v1 "openassist/gateway/api/v1"
)

// EVERY OUTCOME THIS PACKAGE CAN COUNT IS ONE THE CONTRACT NAMES, AND THE OTHER WAY ROUND.
//
// `v1.AllSearchOutcomes` is a hand-written list beside the wire field, and the schema test
// holds `schema.json`'s enum to it — but nothing held it to the constants the broker actually
// writes. A fifth outcome added here would reach the audit counter and the wire's `outcome`
// while the contract still called it illegal. The constants are read from this package's own
// source rather than listed again, so the new one is found without anyone remembering to add
// it to a test.
func TestEveryOutcomeTheBrokerDeclaresIsOneTheContractNames(t *testing.T) {
	files, err := filepath.Glob("*.go")
	if err != nil {
		t.Fatal(err)
	}
	declared := map[string]string{}
	fset := token.NewFileSet()
	for _, path := range files {
		if strings.HasSuffix(path, "_test.go") {
			continue
		}
		file, err := parser.ParseFile(fset, path, nil, 0)
		if err != nil {
			t.Fatalf("parsing %s: %v", path, err)
		}
		for _, decl := range file.Decls {
			gen, ok := decl.(*ast.GenDecl)
			if !ok || gen.Tok != token.CONST {
				continue
			}
			for _, spec := range gen.Specs {
				values := spec.(*ast.ValueSpec)
				for i, name := range values.Names {
					if !strings.HasPrefix(name.Name, "Outcome") {
						continue
					}
					if i >= len(values.Values) {
						t.Fatalf("%s has no literal value this test can read", name.Name)
					}
					lit, ok := values.Values[i].(*ast.BasicLit)
					if !ok || lit.Kind != token.STRING {
						t.Fatalf("%s is not a string literal this test can read", name.Name)
					}
					value, err := strconv.Unquote(lit.Value)
					if err != nil {
						t.Fatalf("%s: %v", name.Name, err)
					}
					declared[name.Name] = value
				}
			}
		}
	}
	if len(declared) < 4 {
		t.Fatalf("only %d Outcome constants read (%v) — the scan narrowed", len(declared), declared)
	}

	contract := map[string]bool{}
	for _, value := range v1.AllSearchOutcomes() {
		contract[value] = true
	}
	written := map[string]bool{}
	for name, value := range declared {
		written[value] = true
		if !contract[value] {
			t.Errorf("broker.%s = %q is an outcome the broker can count and the wire can carry, "+
				"and v1.AllSearchOutcomes does not name it", name, value)
		}
	}
	for value := range contract {
		if !written[value] {
			t.Errorf("v1.AllSearchOutcomes names %q, which no broker.Outcome constant writes", value)
		}
	}
}
