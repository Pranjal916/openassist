package shell

import (
	"strings"

	"mvdan.cc/sh/v3/syntax"
)

// GIT (docs/specs/shell-allowlist.md, "The table: six kinds of row"). git's own options come first, then a subcommand. A subcommand with no option that runs a command is a data row; one that owns such an option is an options row; an
// unlisted subcommand pauses, which also stops `git x` where `x` is an alias. The configuration rules (`-c`, `config`, a clone's `-c`) are gitconfig.go's, asked of the same lists.
var gitGlobalFlags = map[string]bool{
	"--no-pager": true, "-P": true, "--paginate": true, "-p": true, "--no-replace-objects": true, "--bare": true, "--no-optional-locks": true,
	"--literal-pathspecs": true, "--glob-pathspecs": true, "--noglob-pathspecs": true, "--icase-pathspecs": true, "--no-advice": true, "--no-lazy-fetch": true,
	"--version": true, "--help": true, "-h": true, "--html-path": true, "--man-path": true, "--info-path": true,
}

// gitTexts is a word list as the old configuration helpers read it: a literal as it is, and a computed word as its literal head and then a variable, so a `-c user.name="$n"` keeps its key.
func (r *strictReader) gitTexts(words []*syntax.Word) []string {
	out := make([]string, len(words))
	for i, w := range words {
		if sw := r.classify(w); sw.lit {
			out[i] = sw.text
		} else {
			out[i] = sw.prefix + "$x"
		}
	}
	return out
}

func (r *strictReader) git(words []*syntax.Word) {
	i := 0
	for ; i < len(words); i++ {
		w := r.classify(words[i])
		if !w.lit {
			r.bounce(ReasonComputedWord, "git") // where the subcommand or one of git's options stands: `git "$sub" x` may be `-c` or an alias
			return
		}
		text := w.text
		name, _, glued := strings.Cut(text, "=")
		switch {
		case !strings.HasPrefix(text, "-"):
			r.gitSub(text, words[i+1:], words)
			return
		case text == "-c" || text == "--config-env":
			if i+1 >= len(words) {
				return
			}
			if v := r.classify(words[i+1]); !v.oneField || !strings.Contains(r.gitTexts(words[i+1 : i+2])[0], "=") && !v.lit || !configAssignmentIsInert(r.gitTexts(words[i+1 : i+2])[0]) {
				r.ask(ReasonExecOption, "git -c")
				return
			}
			i++
		case strings.HasPrefix(text, "--config-env="):
			if !configAssignmentIsInert(strings.TrimPrefix(text, "--config-env=")) {
				r.ask(ReasonExecOption, "git -c")
				return
			}
		case strings.HasPrefix(text, "--exec-path="):
			r.ask(ReasonExecOption, "git --exec-path")
			return
		case gitValuedOptions[name] && !glued:
			if i+1 < len(words) && !r.classify(words[i+1]).oneField {
				r.bounce(ReasonComputedWord, "git")
				return
			}
			i++
		case gitValuedOptions[name] || gitGlobalFlags[text]:
		default:
			r.ask(ReasonUnknownOption, safeLabel("git", text))
			return
		}
	}
}

// gitSub reads one subcommand's words. all is the whole word list, for a row the owner taught.
func (r *strictReader) gitSub(sub string, rest, all []*syntax.Word) {
	row := gitSubs[sub]
	if row == nil {
		if !r.learnedAllows("git", append([]*syntax.Word{{Parts: []syntax.WordPart{&syntax.Lit{Value: "git"}}}}, all...)) {
			r.ask(ReasonUnknownProgram, safeLabel("git", sub))
		}
		return
	}
	if row.kind == kData {
		return
	}
	label := "git " + sub
	res := r.options(label, row.set, rest, false)
	if !res.ok {
		return
	}
	texts := r.gitTexts(rest)
	switch sub {
	case "config":
		if gitConfigWrites(texts) {
			r.ask(ReasonExecOption, label)
		}
	case "clone":
		if cloneConfigRuns(texts) {
			r.ask(ReasonExecOption, label+" -c")
		}
	case "bisect":
		if firstOperand(texts) == "run" {
			r.ask(ReasonExecOption, label+" run")
		}
	case "submodule":
		if firstOperand(texts) == "foreach" {
			r.ask(ReasonExecOption, label+" foreach")
		}
	}
	// The operands of a subcommand that fetches or pushes (`git pull origin "$b"`) are names a computed value may turn into an option: the engine has read each as literal or
	// operand-proven (`"origin/$b"`, `-- "$b"`, a name the line binds once), so a bare unknown word has already paused (docs/specs/shell-allowlist.md, "Named shapes").
}
