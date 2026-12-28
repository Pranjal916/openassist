package childenv

import (
	"go/ast"
	"go/parser"
	"go/token"
	"os"
	"reflect"
	"regexp"
	"strings"
	"testing"
)

// A CHILD IS GIVEN THE NAMED VARIABLES AND NOTHING ELSE, compared byte for byte.
//
// The lookup here answers every name it is asked, which is the shape of the environment
// this gateway actually runs in: a process started from a terminal carries the owner's
// agent socket, their cloud credentials and this gateway's own token path. If Build ever
// grows a path that copies what it is given rather than asking for what it wants, this is
// the test that sees it.
func TestAChildIsGivenTheNamedVariablesAndNoOthers(t *testing.T) {
	answersAnything := func(name string) (string, bool) { return "value-of-" + name, true }

	got := Build(answersAnything).Environ()
	want := []string{
		"HOME=value-of-HOME",
		"LANG=value-of-LANG",
		"PATH=value-of-PATH",
		"TMPDIR=value-of-TMPDIR",
		"TZ=value-of-TZ",
	}
	if !reflect.DeepEqual(got, want) {
		t.Errorf("a child's environment is\n  %v\nand the contract says\n  %v", got, want)
	}
}

// A NAME THIS PACKAGE DOES NOT LIST CANNOT BE RESOLVED, even when this process holds it.
//
// This is the half the classifier depends on. Reading the gateway's own value for a
// variable the child will not carry makes the gateway predict a write to one file while
// the child writes to another — and record the first one as the thing a person approved.
func TestANameThisPackageDoesNotListCannotBeResolved(t *testing.T) {
	t.Setenv("SSH_AUTH_SOCK", "/private/tmp/agent.sock")
	t.Setenv("HOME", "/Users/owner")

	env := Child()

	if _, ok := env.Lookup("SSH_AUTH_SOCK"); ok {
		t.Error("the agent socket resolved; a child that can sign with the owner's key is " +
			"not contained by a profile that denies it the network")
	}
	if home, ok := env.Lookup("HOME"); !ok || home != "/Users/owner" {
		t.Errorf("HOME resolved to %q/%v, and a child that does not know its home cannot "+
			"be predicted for", home, ok)
	}
	if env.Home() != "/Users/owner" {
		t.Errorf("Home() is %q, which is what ~ expands to for both readers", env.Home())
	}
}

// A CREDENTIAL-SHAPED NAME MAY NOT JOIN THE LIST, and this is a rule rather than a roll
// call of the names somebody thought of.
//
// The gateway's own configuration is on the same footing: a child told where this service
// binds, which file holds its bearer and where its audit log lives has been handed the map
// to the thing containing it.
func TestNoCredentialOrGatewaySettingIsPassedToAChild(t *testing.T) {
	secretShaped := regexp.MustCompile(`(?i)(KEY|TOKEN|SECRET|PASSWORD|PASSPHRASE|CREDENTIAL|AUTH)`)
	for _, name := range Names {
		if match := secretShaped.FindString(name); match != "" {
			t.Errorf("%s carries %q and is passed to every child this gateway forks. A "+
				"child needs a working directory, not a way to prove it is the owner.",
				name, match)
		}
		if strings.HasPrefix(name, "OPENASSIST_") {
			t.Errorf("%s is this gateway's own configuration. A child holding it knows "+
				"where the boundary keeps its bearer and its record.", name)
		}
	}
}

// NOTHING HERE READS THE WHOLE ENVIRONMENT.
//
// The package doc's claim, checked. A filter over os.Environ is the shape this package
// exists instead of: it enumerates what is forbidden, and the process this gateway
// inherits from holds whatever launched it.
func TestNothingHereReadsTheWholeEnvironment(t *testing.T) {
	banned := map[string]string{
		"os.Environ":      "the whole environment, to be filtered. Name what a child needs",
		"syscall.Environ": "the whole environment by another road",
	}

	entries, err := os.ReadDir(".")
	if err != nil {
		t.Fatalf("reading the package directory: %v", err)
	}

	mentions := 0
	sawTheLookup := false
	files := 0
	for _, entry := range entries {
		if !strings.HasSuffix(entry.Name(), ".go") || strings.HasSuffix(entry.Name(), "_test.go") {
			continue
		}
		files++
		file, perr := parser.ParseFile(token.NewFileSet(), entry.Name(), nil, 0)
		if perr != nil {
			t.Fatalf("%s does not parse: %v", entry.Name(), perr)
		}
		// Every package-qualified MENTION, not every call. `Build(os.Environ)` never calls
		// it here and reads the whole environment just the same, and the first draft of this
		// sweep looked only at calls — where it could not see the one reference this package
		// is known to make, and said so.
		ast.Inspect(file, func(node ast.Node) bool {
			sel, ok := node.(*ast.SelectorExpr)
			if !ok {
				return true
			}
			pkg, ok := sel.X.(*ast.Ident)
			if !ok {
				return true
			}
			mentions++
			name := pkg.Name + "." + sel.Sel.Name
			if name == "os.LookupEnv" {
				sawTheLookup = true
			}
			if why, forbidden := banned[name]; forbidden {
				t.Errorf("%s names %s — %s", entry.Name(), name, why)
			}
			return true
		})
	}

	// A sweep that finds nothing passes forever. These two say it was looking: the package
	// has source, and the matcher recognises the one qualified call this package is known
	// to make.
	if files == 0 || mentions == 0 {
		t.Fatalf("the sweep read %d files and found %d package-qualified names — it is "+
			"not looking at anything", files, mentions)
	}
	if !sawTheLookup {
		t.Fatal("the sweep did not find os.LookupEnv, which Child hands to Build. It " +
			"cannot recognise a package-qualified name, so it cannot recognise a banned one")
	}
}
