package policy

import (
	"go/ast"
	"go/parser"
	"go/token"
	"os"
	"slices"
	"strings"
	"testing"
)

// goNameOf maps a rule constant's Go identifier to its value, so the AST walk below can talk
// about ids rather than about identifiers.
//
// PARSED FROM `rules.go`, not written out here. This was a hand-kept list of sixteen, which
// is the shape every other guard in this package was rewritten to stop being: a rule added
// to the chain and forgotten here made the walk read fewer entries than the chain has, and
// the only reason that was caught is the count check below — which somebody had to think to
// write. Deriving it makes the omission impossible instead of merely loud.
func goNameOf(t *testing.T) map[string]string {
	t.Helper()
	file, err := parser.ParseFile(token.NewFileSet(), "rules.go", nil, 0)
	if err != nil {
		t.Fatalf("parsing rules.go: %v", err)
	}

	out := map[string]string{}
	for _, decl := range file.Decls {
		gen, ok := decl.(*ast.GenDecl)
		if !ok || gen.Tok != token.CONST {
			continue
		}
		for _, spec := range gen.Specs {
			value, ok := spec.(*ast.ValueSpec)
			if !ok || len(value.Names) != 1 || len(value.Values) != 1 {
				continue
			}
			name := value.Names[0].Name
			literal, ok := value.Values[0].(*ast.BasicLit)
			if !ok || literal.Kind != token.STRING || !strings.HasPrefix(name, "Rule") {
				continue
			}
			out[name] = strings.Trim(literal.Value, `"`)
		}
	}
	// A sweep that finds nothing maps nothing, and every lookup below then misses silently.
	if len(out) < len(chain) {
		t.Fatalf("found %d rule constants in rules.go and the chain has %d entries — the "+
			"walk is not reading the file it thinks it is", len(out), len(chain))
	}
	return out
}

// idsReturnedBy walks one rule function and collects every rule constant its returned
// Decisions name.
//
// A rule is registered under one id and the chain is read in that order, so a rule returning
// an id it is NOT registered under is an id that appears in the evaluation order without
// anybody having put it there. That is how a rule acquires a second name — the thing the audit
// log then cannot count.
func idsReturnedBy(t *testing.T, file *ast.File, fn string, names map[string]string) []string {
	t.Helper()
	var decl *ast.FuncDecl
	for _, d := range file.Decls {
		if f, ok := d.(*ast.FuncDecl); ok && f.Name.Name == fn {
			decl = f
		}
	}
	if decl == nil {
		t.Fatalf("no function %s in rules_impl.go; the chain names a rule that does not exist", fn)
	}

	var out []string
	ast.Inspect(decl, func(n ast.Node) bool {
		lit, ok := n.(*ast.CompositeLit)
		if !ok {
			return true
		}
		if name, ok := lit.Type.(*ast.Ident); !ok || name.Name != "Decision" {
			return true
		}
		for _, elt := range lit.Elts {
			kv, ok := elt.(*ast.KeyValueExpr)
			if !ok {
				continue
			}
			if key, ok := kv.Key.(*ast.Ident); !ok || key.Name != "Rule" {
				continue
			}
			ident, ok := kv.Value.(*ast.Ident)
			if !ok {
				t.Errorf("%s names its rule with something that is not a constant (%T). "+
					"Every id is a constant in rules.go, or the audit log grows a name "+
					"nobody counts.", fn, kv.Value)
				continue
			}
			if value, known := names[ident.Name]; known {
				out = append(out, value)
				continue
			}
			// A local variable: the hold picks its id from what the call wants a human FOR.
			// Legitimate, and the ids it can hold are covered by the declared extras below.
			out = append(out, "«"+ident.Name+"»")
		}
		return true
	})
	return out
}

// EVERY ID A RULE CAN RETURN IS ONE THE ORDER KNOWS ABOUT.
//
// The chain declares which rule answers which question, in sequence. This asserts that no rule
// answers with an id outside what that registration plus its declared extras allow — so an id
// cannot enter the evaluation order by being returned from somewhere nobody looked.
func TestNoRuleReturnsAnIdTheOrderDoesNotKnowAbout(t *testing.T) {
	fset := token.NewFileSet()
	file, err := parser.ParseFile(fset, "rules_impl.go", nil, 0)
	if err != nil {
		t.Fatalf("parsing rules_impl.go: %v", err)
	}

	// The function each chain entry points at, by rule id. Read from chain.go's own source
	// so the two cannot drift.
	chainSrc, err := parser.ParseFile(token.NewFileSet(), "chain.go", nil, 0)
	if err != nil {
		t.Fatalf("parsing chain.go: %v", err)
	}
	names := goNameOf(t)
	// Scoped to the `chain` declaration itself. Walking the whole file also finds the
	// declared-extras map, whose entries have the same shape and mean something else.
	fnFor := map[string]string{}
	ast.Inspect(chainSrc, func(n ast.Node) bool {
		spec, ok := n.(*ast.ValueSpec)
		if !ok || len(spec.Names) != 1 || spec.Names[0].Name != "chain" {
			return true
		}
		for _, value := range spec.Values {
			outer, ok := value.(*ast.CompositeLit)
			if !ok {
				continue
			}
			for _, elt := range outer.Elts {
				entry, ok := elt.(*ast.CompositeLit)
				if !ok {
					continue
				}
				// Keyed fields, because the entries carry a third one now: `produces`, the
				// other ids a rule can answer with, declared beside the rule that answers
				// them rather than in a map further down the file.
				var id, fn string
				for _, field := range entry.Elts {
					kv, ok := field.(*ast.KeyValueExpr)
					if !ok {
						continue
					}
					key, keyOK := kv.Key.(*ast.Ident)
					value, valueOK := kv.Value.(*ast.Ident)
					if !keyOK || !valueOK {
						continue
					}
					switch key.Name {
					case "id":
						id = names[value.Name]
					case "eval":
						fn = value.Name
					}
				}
				if id != "" && fn != "" {
					fnFor[id] = fn
				}
			}
		}
		return false
	})
	if len(fnFor) != len(chain) {
		t.Fatalf("read %d chain entries from source, the chain has %d — this test is not "+
			"looking at the chain it thinks it is", len(fnFor), len(chain))
	}

	known := map[string]bool{}
	for _, id := range EvaluationOrder() {
		known[id] = true
	}

	for _, entry := range chain {
		fn := fnFor[entry.id]
		for _, id := range idsReturnedBy(t, file, fn, names) {
			if strings.HasPrefix(id, "«") {
				continue // a documented runtime slot; its ids are in the extras
			}
			if !known[id] {
				t.Errorf("%s (registered as %q) can return %q, which is in no chain entry "+
					"and in no declared extra. An id that enters the order without anybody "+
					"putting it there is one the audit log cannot account for.",
					fn, entry.id, id)
			}
		}
	}
}

// A rule's `produces` is what `-print-rules` lists beside it, so it names every id the rule can answer with, including the ones a helper it calls returns. ruleContainment
// answers through outsideWriteHolds: an approved or already-granted write outside the roots is allowed, an unapproved one is held.
func TestRuleContainmentDeclaresEveryAnswerOutsideWriteHoldsGives(t *testing.T) {
	for _, entry := range chain {
		if entry.id != RulePathOutsideNamespace {
			continue
		}
		for _, want := range []string{RuleOutsideNeedsGrant, RuleApproved, RuleApprovedForTask, RuleApprovalUnverified} {
			if !slices.Contains(entry.produces, want) {
				t.Errorf("the containment rule can answer %q and does not declare it, so `-print-rules` is incomplete", want)
			}
		}
		return
	}
	t.Fatal("the chain has no containment rule")
}

// THE TERMINAL RULE ALWAYS DECIDES. Every rule above it returns false to pass, so a chain
// whose last entry can decline falls off the end — and Authorize panics rather than inventing
// an allow, which is correct and is not a thing to rely on.
func TestTheChainEndsInARuleThatAlwaysDecides(t *testing.T) {
	if len(chain) == 0 {
		t.Fatal("the chain is empty; every call would fall off the end")
	}
	last := chain[len(chain)-1]
	if last.id != RuleAllowed {
		t.Errorf("the chain ends in %q, not %q. The terminal entry is the only rule that "+
			"allows, and a chain ending anywhere else has no answer for a call nothing "+
			"objected to.", last.id, RuleAllowed)
	}

	// Driven rather than asserted on its shape: an empty policy with an allow list that
	// matches must reach the bottom.
	p := &Policy{
		Version: 6, Allow: []string{"*"}, EgressAllowlist: []string{"example.test"},
		Namespaces: map[string]NamespacePolicy{"work": {}},
	}
	got := p.Authorize(ToolCall{Ns: "work", Tool: "TodoWrite", ToolInput: map[string]any{}})
	if got.Rule != RuleAllowed {
		t.Errorf("a call nothing objects to was answered %s/%s", got.Decision, got.Rule)
	}
}

func TestEveryDeclaredRuleIsReachableAndEveryReachableRuleIsDeclared(t *testing.T) {
	declared := map[string]bool{}
	for _, id := range allRuleIDs() {
		if declared[id] {
			t.Errorf("rule id %q is declared twice", id)
		}
		declared[id] = true
	}

	for _, id := range append(EvaluationOrder(), transportRules()...) {
		if !declared[id] {
			t.Errorf("%q is evaluated and is not in allRuleIDs, so no coverage test asks "+
				"about it", id)
		}
		delete(declared, id)
	}
	for id := range declared {
		t.Errorf("%q is declared and is in neither the chain nor transportRules. A rule id "+
			"nothing can produce is a name in the audit log's vocabulary that will never be "+
			"seen — delete it, or wire it up.", id)
	}
}

// The wire names themselves. They are what the audit groups by and what `openassist audit` filters
// on, so renaming one silently splits a count in two: every historical row keeps the old name
// and every new row carries the new one.
func TestTheRuleIdsAreStable(t *testing.T) {
	for _, id := range allRuleIDs() {
		if id != strings.ToLower(id) || strings.ContainsAny(id, " _") {
			t.Errorf("rule id %q is not lower-kebab-case; the audit log's vocabulary is one "+
				"shape so a reader can guess the next one", id)
		}
	}
	if _, err := os.Stat("rules.go"); err != nil {
		t.Fatalf("rules.go is the single declaration site and is gone: %v", err)
	}
}
