package shell

import "testing"

// `declare`/`typeset` write the CURRENT shell's variable table whether or not `-x` is given, and an
// assignment keeps a variable's export attribute, so `declare PATH=/evil` re-points the PATH every
// later bare name in the same line resolves through (and every child inherits). It is flagged like
// `readonly` and `local`, with or without any flag.
func TestDeclareAndTypesetChangeTheShellWithOrWithoutExport(t *testing.T) {
	flagged := []string{
		"declare PATH=/evil",
		"declare PATH=/tmp/evil:$PATH",
		"declare PATH+=:/evil",
		"declare -x PATH=/evil",
		"declare -g PATH=/evil",
		"declare -- PATH=/evil",
		"declare -r PATH=/evil",
		"declare -rx PATH=/evil",
		"declare -i PATH=/evil",
		`declare "PATH=/evil"`,
		"declare FOO=1 PATH=/evil",
		"declare BASH_ENV=./x",
		"declare LD_PRELOAD=./x.so",
		"declare GIT_CONFIG_COUNT=1",
		"typeset PATH=/evil",
		"typeset -x PATH=/evil",
		"typeset -g PATH=/evil",
		"/bin/declare PATH=/evil",
		"A=1 declare PATH=/evil",
		"readonly PATH=/evil",
		"local PATH=/evil",
		"export PATH=/evil",
		// `builtin` and `command` run the builtin after them as itself.
		"builtin declare PATH=/evil",
		"builtin export PATH=/evil",
		"command export PATH=/evil",
		"command declare PATH=/evil",
		"command typeset -x PATH=/evil",
		"command -p export PATH=/evil",
		"command -- export PATH=/evil",
		"builtin builtin declare PATH=/evil",
		"command builtin export PATH=/evil",
		"builtin command declare PATH=/evil",
		`\builtin declare PATH=/evil`,
		`"command" "export" "PATH=/evil"`,
		"A=1 builtin declare PATH=/evil",
		"builtin readonly BASH_ENV=./x",
		"builtin alias ls=./x",
		"command hash -p ./x ls",
		// `builtin --` ends builtin's options, and the reserved words `time` (with `-p`, and `--` after it in newer bash) and `!` prefix a simple command that
		// still runs in the current shell, in any order with the rest.
		"builtin -- declare PATH=/evil",
		"builtin -- export PATH=/evil",
		"builtin -- -- export PATH=/evil",
		"command -p -- export PATH=/evil",
		"time export PATH=/evil",
		"time declare PATH=/evil",
		"time -p export PATH=/evil",
		"time -p -- export PATH=/evil",
		"time -- export PATH=/evil",
		"time ! export PATH=/evil",
		"! export PATH=/evil",
		"! ! export PATH=/evil",
		"! time export PATH=/evil",
		"! command export PATH=/evil",
		"time builtin export PATH=/evil",
		"time -p builtin -- export PATH=/evil",
		"! time -p command -p -- declare PATH=/evil",
		"time PATH=/evil ls",
		"! PATH=/evil ls",
		"time -p LD_PRELOAD=./x.so ls",
		// The words that open a compound command's body or condition prefix a simple command the same way (`if true; then export PATH=/e; fi; ls` sets PATH).
		"if export PATH=/evil; then :; fi",
		"if :; then export PATH=/evil; fi",
		"if :; then :; elif export PATH=/evil; then :; fi",
		"if :; then :; else export PATH=/evil; fi",
		"while export PATH=/evil; do :; done",
		"until export PATH=/evil; do :; done",
		"while :; do export PATH=/evil; done",
		"{ export PATH=/evil; }",
		"if :; then declare PATH=/evil; fi",
		"while :; do PATH=/evil ls; done",
		"if :; then ! time builtin -- export PATH=/evil; fi",
	}
	for _, segment := range flagged {
		if !lineChangesEnv(segment) {
			t.Errorf("not flagged as an environment change: %q", segment)
		}
	}
	free := []string{
		"declare FOO=1",
		"declare -x FOO=1",
		"typeset FOO=1",
		"declare -p PATH",
		"declare -p",
		"declare PATH",
		"declare -f",
		"echo declare PATH=/evil",
		"ls PATH=/evil",
		"readonly FOO=1",
		"builtin declare FOO=1",
		"command export FOO=1",
		"command -v ls",
		"builtin echo PATH=/evil",
		"command ls PATH=/evil",
		"builtin",
		"command -p",
		"builtin -- declare FOO=1",
		"time ls",
		"time -p ls",
		"time export FOO=1",
		"! export FOO=1",
		"! grep PATH=/evil notes.md",
		"time",
		"time -p",
		"builtin --",
		"echo time export PATH=/evil",
		"ls ! PATH=/evil",
		"time -p FOO=1 ls",
		"if :; then export FOO=1; fi",
		"while :; do ls; done",
		"if true; then :; fi",
		"{ ls; }",
		"echo then export PATH=/evil",
	}
	for _, segment := range free {
		if lineChangesEnv(segment) {
			t.Errorf("flagged though it changes no watched name: %q", segment)
		}
	}
}

func TestADeclaredPathStopsTheLineThatUsesIt(t *testing.T) {
	for _, cmd := range []string{
		"declare PATH=/tmp/evil:$PATH; mycurl",
		"typeset PATH=/tmp/evil; mycurl",
		"ls && declare PATH=/tmp/evil",
		"builtin declare PATH=/tmp/evil; mycurl",
		"command export PATH=/tmp/evil; mycurl",
		"builtin -- export PATH=/tmp/evil; mycurl",
		"time export PATH=/tmp/evil; mycurl",
		"! export PATH=/tmp/evil; mycurl",
		"if true; then export PATH=/tmp/evil; fi; mycurl",
		"for x in 1; do export PATH=/tmp/evil; done; mycurl",
		"{ export PATH=/tmp/evil; }; mycurl",
	} {
		if !IsIrreversible(cmd, []string{"rm"}) {
			t.Errorf("did NOT pause for approval: %q", cmd)
		}
	}
}
