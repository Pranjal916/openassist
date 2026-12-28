// Package childenv is the environment a child process launched by this gateway receives,
// and the gateway's own answer to "what will $HOME mean when that command runs".
//
// ONE LIST, TWO READERS, AND THAT IS THE WHOLE REASON THIS IS A PACKAGE. The broker builds
// a child's environment from it; the command classifier predicts a redirection's target
// from it. A classifier reading the gateway's environment while the child is given a
// different one predicts the wrong file — and records that wrong file as the thing a person
// approved.
//
// # Why the set is named rather than filtered
//
// There is no constructor here that reads the whole environment and removes what it does
// not like. A filter is a list of what is forbidden, and the process this gateway runs in
// inherits whatever launched it: a shell the owner typed in, a launchd job, a test harness.
// Nobody can enumerate what that holds. Naming the five is a list of what is PERMITTED, so
// a variable nobody thought of is absent by construction rather than by vigilance.
//
// Four of the names a reader will look for and not find are worth saying out loud, because
// their absence is the point:
//
//	SSH_AUTH_SOCK   a socket that signs with the owner's key on request
//	ANTHROPIC_API_KEY and its kin   a credential this gateway must never hold, let alone pass on
//	OPENASSIST_*        this gateway's own bind address, token file and data root
//	AWS_*, GITHUB_TOKEN, and every other bearer a terminal accumulates
//
// # What a shell adds on its own
//
// A shell sets PWD, OLDPWD, SHLVL and _ itself from the process it is given, so they are
// not here and their absence changes nothing about the child. It does mean this package
// cannot resolve them, which is the honest answer: a target spelled with one is a target
// the gateway declines to predict.
package childenv

import (
	"os"
	"sort"
)

// Names are the environment variables a child is given, and the only ones. Each is here
// because a child that lacks it is broken rather than merely contained.
var Names = []string{
	// Where the shell finds a program. Without it a child gets the C library's fallback
	// (/usr/bin:/bin) and a command the owner installed is "not found".
	"PATH",
	// What ~ means, to the child and to the classifier alike — the owner's real home, so a
	// child told its home is somewhere else would have the gateway predicting a ~/notes
	// write lands in scratch.
	"HOME",
	// Where a child writes a temporary file. Absent, tools fall back to /tmp, which is
	// shared with every other process on the machine.
	"TMPDIR",
	// Text encoding. A child without it decodes UTF-8 as ASCII and mangles any output
	// that is not English.
	"LANG",
	// The zone a date is printed in. A wrong zone is a wrong answer, silently.
	"TZ",
}

// Env is a complete child environment: the names above and nothing else.
//
// The map is unexported and Build is the only way to fill one, so there is no call site
// anywhere that can add a name to an environment after it has been built.
type Env struct {
	vars map[string]string
}

// Build asks for each name in Names, in turn, and takes what it is given.
//
// The lookup is a parameter so a test can hand it a source that answers every name it is
// asked — which is how the guarantee is tested: the result must still hold five.
func Build(lookup func(string) (string, bool)) Env {
	vars := make(map[string]string, len(Names))
	for _, name := range Names {
		if value, ok := lookup(name); ok {
			vars[name] = value
		}
	}
	return Env{vars: vars}
}

// Child is the environment a child of THIS process would be given.
//
// Deliberately not cached. It costs five lookups, and a cached answer would freeze whatever
// the first caller happened to see — which in a test is whatever ran before it.
func Child() Env { return Build(os.LookupEnv) }

// Lookup answers for a name the child will carry, and refuses every other name.
//
// The refusal is the useful half. A name absent here is a name the child will not have, so
// a caller expanding `$SOMETHING` gets told it cannot be resolved rather than being handed
// this process's value for it.
func (e Env) Lookup(name string) (string, bool) {
	value, ok := e.vars[name]
	return value, ok
}

// Home is what ~ expands to, or "" when this process has no home to pass on.
func (e Env) Home() string { return e.vars["HOME"] }

// Environ renders the environment in the form exec takes, sorted so that two builds of the
// same environment are the same bytes — which is what lets a test compare one.
func (e Env) Environ() []string {
	out := make([]string, 0, len(e.vars))
	for name, value := range e.vars {
		out = append(out, name+"="+value)
	}
	sort.Strings(out)
	return out
}
