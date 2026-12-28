package shell

import (
	"go/ast"
	"go/parser"
	"go/token"
	"os/exec"
	"path/filepath"
	"slices"
	"strings"
	"testing"
)

// The strict reader is a closed walk: each node type of the parser is either read by name or pauses by default. This lists what each interface holds today, read from the parser's own
// source, so an upgrade that adds a type fails here until someone decides what the reader does with it. A type under `handled` is read; one under `pauses` falls to the default arm.
var parserNodes = map[string]struct{ handled, pauses []string }{
	"commandNode": {
		handled: []string{"CallExpr", "IfClause", "WhileClause", "ForClause", "CaseClause", "Block", "Subshell", "BinaryCmd", "FuncDecl", "ArithmCmd", "TestClause", "DeclClause", "LetClause", "TimeClause", "CoprocClause"},
		pauses:  []string{"TestDecl"},
	},
	"loopNode":       {handled: []string{"WordIter", "CStyleLoop"}},
	"wordPartNode":   {handled: []string{"Lit", "SglQuoted", "DblQuoted", "ParamExp", "CmdSubst", "ArithmExp", "ProcSubst", "BraceExp"}, pauses: []string{"ExtGlob"}},
	"arithmExprNode": {handled: []string{"BinaryArithm", "UnaryArithm", "ParenArithm", "Word"}, pauses: []string{"FlagsArithm"}},
	"testExprNode":   {handled: []string{"BinaryTest", "UnaryTest", "ParenTest", "Word"}},
}

func TestEveryNodeTypeOfTheParserIsReadOrPauses(t *testing.T) {
	out, err := exec.Command("go", "list", "-m", "-f", "{{.Dir}}", "mvdan.cc/sh/v3").Output()
	if err != nil {
		t.Skipf("the parser's source is not at hand: %v", err)
	}
	file, err := parser.ParseFile(token.NewFileSet(), filepath.Join(strings.TrimSpace(string(out)), "syntax", "nodes.go"), nil, 0)
	if err != nil {
		t.Fatal(err)
	}
	found := map[string][]string{}
	for _, decl := range file.Decls {
		fn, ok := decl.(*ast.FuncDecl)
		if !ok || fn.Recv == nil || len(fn.Recv.List) != 1 || fn.Body == nil || len(fn.Body.List) != 0 {
			continue
		}
		if _, known := parserNodes[fn.Name.Name]; !known {
			continue
		}
		if star, ok := fn.Recv.List[0].Type.(*ast.StarExpr); ok {
			if id, ok := star.X.(*ast.Ident); ok {
				found[fn.Name.Name] = append(found[fn.Name.Name], id.Name)
			}
		}
	}
	for marker, want := range parserNodes {
		have := found[marker]
		known := append(slices.Clone(want.handled), want.pauses...)
		slices.Sort(have)
		slices.Sort(known)
		if !slices.Equal(have, known) {
			t.Errorf("%s: the parser has %v, the reader accounts for %v", marker, have, known)
		}
	}
}

// A type the reader pauses on does pause where it stands. FlagsArithm is zsh's and the bash parser never makes one.
func TestThePausedNodeTypesPause(t *testing.T) {
	for _, line := range []string{`@test "x" { ls; }`, `git pull origin @(a|b)`} {
		if v := readsStrict(line); !v.Paused {
			t.Errorf("%q was read to the end", line)
		}
	}
}
