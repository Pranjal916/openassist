package shell

import (
	"encoding/json"
	"regexp"
	"slices"
	"strings"
)

// SOME COMMANDS RUN AN OPERAND AS A COMMAND without being a wrapper this package peels: `ssh host $SHELL -c '…'`, `docker exec c $SHELL -c '…'`, `kubectl exec pod -- $SHELL -c '…'` and
// `entr $SHELL -c '…'` start the shell on the other side of a connection, a container or a file watcher. Each stays a named command (the pattern list and the network rule ask about
// its own name, and a ceiling may admit `kubectl get pods`), and its OWN words are not asked what computedShellAmong asks: `kubectl exec "$pod" -c "$container" -- ls` takes `-c` for a
// container name, as `psql "$url" -c 'select 1'` takes it for a statement. Only the words it hands on as the command are asked, which is where each command's grammar says they begin.
//
// What runs on the other side is not read, only whether the shell that starts it is computed: a container's own commands are not asked about (`docker run -v /:/host alpine rm -rf /host/y`
// passes, as the pattern list names no `rm` of the host's), and neither is a remote's.

// operandCommand is the words a command hands on as the command it runs (after the host, after the container or image, after `--`, past the file watcher's flags), and whether the
// command is one of these. A computed word where that grammar cannot place the start is read as no command: the caller pauses on none of it. A container's `--entrypoint` is the
// program the words after the image are handed to, so its value leads them (`docker run --entrypoint "$SHELL" img -c 'ls'` is `$SHELL -c 'ls'`).
func operandCommand(name string, args []string) ([]string, bool) {
	switch strings.ToLower(commandWord(removeQuotes(name))) {
	case "ssh":
		return afterOperand(args, sshValued, 1, false)
	case "kubectl", "oc":
		for i, arg := range args {
			if removeQuotes(arg) == "--" {
				return args[i+1:], true
			}
		}
		// The deprecated syntax has no `--`: `kubectl exec pod $SHELL -c '…'` and `oc rsh pod $SHELL -c '…'` hand on what follows the pod.
		for i, arg := range args {
			if sub := strings.ToLower(removeQuotes(arg)); sub == "exec" || sub == "rsh" {
				return afterOperand(args[i+1:], kubectlValued, 1, true)
			}
		}
		return nil, true
	case "docker", "podman", "nerdctl":
		for i, arg := range args {
			if sub := strings.ToLower(removeQuotes(arg)); sub == "exec" || sub == "run" || sub == "create" {
				rest := args[i+1:]
				handed, ok := afterOperand(rest, containerValued, 1, false)
				if sub != "exec" {
					// The options are what stands before the words handed on: past the image `--entrypoint` is the program's own.
					if entrypoint, found := containerEntrypoint(rest[:len(rest)-len(handed)]); found {
						handed = append(entrypoint, handed...)
					}
				}
				return handed, ok
			}
		}
		return nil, true
	case "entr":
		return afterOperand(args, "", 0, false)
	}
	return nil, false
}

// containerEntrypoint is the words of the last `--entrypoint` among the options before the image (`--entrypoint=X`, or `--entrypoint X`): a repeated string flag keeps its last value, so
// `docker run --entrypoint sh --entrypoint "$SHELL" img -c 'ls'` runs `$SHELL`. podman takes a JSON array for it, whose first element is the program and the rest its leading
// arguments (`--entrypoint '["sh","-c"]' img 'rm x'` runs `sh -c 'rm x'`), so a value that opens with `[` is read as its elements; one that is no array is the single word it is.
func containerEntrypoint(words []string) (value []string, found bool) {
	for i := 0; i < len(words); i++ {
		word := removeQuotes(words[i])
		if word == "--" {
			break
		}
		name, _, glued := strings.Cut(strings.TrimPrefix(word, "--"), "=")
		switch {
		case !strings.HasPrefix(word, "--") || name != "entrypoint":
		case glued:
			value, found = entrypointWords(words[i][strings.Index(words[i], "=")+1:]), true
		case i+1 < len(words):
			value, found = entrypointWords(words[i+1]), true
			i++
		}
	}
	return value, found
}

// entrypointWords is the words an `--entrypoint` value hands on: the elements of a JSON array of strings (each written as a word again, so a computed element stays one), else the value as
// written. The array is read as the shell hands it over, quotes off.
func entrypointWords(written string) []string {
	var elements []string
	if text := strings.TrimSpace(removeQuotes(written)); strings.HasPrefix(text, "[") && json.Unmarshal([]byte(text), &elements) == nil && len(elements) > 0 {
		words := make([]string, len(elements))
		for i, element := range elements {
			words[i] = asWord(element)
		}
		return words
	}
	return []string{written}
}

// asWord writes text as one shell word, expansions left live: a word with whitespace, quotes or an operator is wrapped in double quotes (where `$` still expands), the rest is as it is.
func asWord(text string) string {
	if text != "" && !strings.ContainsAny(text, " \t\n\"'\\;&|<>()") {
		return text
	}
	return `"` + strings.NewReplacer(`\`, `\\`, `"`, `\"`).Replace(text) + `"`
}

// sshValued are ssh's short options that take a value, and containerValued docker's for `exec` and `run`; a value in the next word is stepped over with its option, a glued one (`-ofoo`) is one word.
const (
	sshValued       = "BbcDEeFIiJLlmOopQRSWw"
	containerValued = "euwvpmlcah"
	// kubectlValued are the short options of `kubectl exec` that take a value: the namespace, the container, a file, a server, a selector.
	kubectlValued = "ncfsl"
)

// afterOperand skips the options that open words (a value-taking short letter takes the rest of its cluster, or else the next word; so do the long options named in containerLong) and `skip`
// operands (the host, the container), and returns what follows. Past the last operand everything is the command's own (ssh and docker stop reading options at the host and the image, so
// the `-c` of `docker run alpine -c 'ls'` is the program's), except where flagsAfter says the command takes its flags anywhere (kubectl: `pod -c ctr $SHELL -c '…'`).
func afterOperand(words []string, valued string, skip int, flagsAfter bool) ([]string, bool) {
	for i := 0; i < len(words); i++ {
		word := removeQuotes(words[i])
		switch {
		case word == "--":
			i++
			fallthrough
		case !strings.HasPrefix(word, "-") || word == "-":
			if skip > 0 {
				if skip--; skip == 0 && !flagsAfter {
					return words[min(i+1, len(words)):], true
				}
				continue
			}
			return words[i:], true
		case strings.HasPrefix(word, "--"):
			name, _, glued := strings.Cut(word[2:], "=")
			if !glued && containerLong[name] {
				i++
			}
		default:
			for at, letter := range []byte(word[1:]) {
				if strings.IndexByte(valued, letter) >= 0 {
					if at == len(word)-2 {
						i++
					}
					break
				}
			}
		}
	}
	return nil, true
}

// containerLong are the long options of `docker exec` and `docker run` that take their value in the next word.
var containerLong = map[string]bool{
	"env": true, "env-file": true, "user": true, "workdir": true, "volume": true, "publish": true, "name": true, "network": true, "entrypoint": true, "mount": true,
	"label": true, "memory": true, "cpus": true, "hostname": true, "detach-keys": true, "add-host": true, "platform": true, "restart": true, "log-driver": true,
}

// runsOperandComputedShell reports whether a command that hands its operands on as a command (operandCommand) hands on a shell the line computes: `ssh host $SHELL -c '…'`.
func runsOperandComputedShell(name string, args []string) bool {
	words, ok := operandCommand(name, args)
	return ok && len(words) > 0 && computedShellAmong(words)
}

// PARALLEL RUNS ITS ARGUMENTS AS COMMAND LINES when it is given no command: `parallel ::: 'git push origin main'` runs `git push origin main`, and `echo 'git push' | parallel` runs
// what its input says. parallelLines reads the call: the lines it runs when they are on the line (one `:::` group: each argument, behind the command it is given if any, standing for a `{…}`
// replacement string or after the command), and unread when they are not: no command, or only a replacement string, with the arguments read from the input, a `::::` file or crossed
// `:::` groups, and an option of parallel's that the spec (wrapperSpecs) does not carry, which may take the command's place.
// replacementString is one of parallel's `{…}` strings (`{}`, `{.}`, `{/}`, `{1}`, `{#}`), each standing for the argument or a part of it.
var replacementString = regexp.MustCompile(`\{[^{}\s]*\}`)

func parallelLines(words []string) (lines []string, unread, found bool) {
	return parallelLinesWithin(words, nil)
}

// parallelLinesWithin is parallelLines drawing on budget, the bytes of parallel lines one reading of a whole line may still build (lineFacts): a quoted template that holds another
// `parallel … ::: list` is copied once per argument at each nesting level, so a bound per call multiplies with the nesting (a 240-byte line built lines for 12 s). Past the budget the
// call is unread, and the budget is left spent (negative) for the reader to refuse the line. A nil budget is the bound of one call alone.
func parallelLinesWithin(words []string, budget *int) (lines []string, unread, found bool) {
	at := slices.IndexFunc(words, func(w string) bool { return strings.ToLower(commandWord(removeQuotes(w))) == "parallel" })
	if at < 0 {
		return nil, false, false
	}
	spec, rest := wrapperSpecs["parallel"], words[at+1:]
	i := 0
options:
	for ; i < len(rest); i++ {
		text, computed := literalHead(rest[i])
		switch {
		case strings.HasPrefix(text, ":::"):
			break options
		case computed && (text == "" || text[0] == '-'):
			return nil, true, true
		case text == "--":
			i++
			break options
		case !strings.HasPrefix(text, "-") || text == "-":
			break options
		case strings.HasPrefix(text, "--"):
			name, _, glued := strings.Cut(text, "=")
			opt, ok := spec.long[name]
			if !ok {
				opt, ok = uniqueLong(spec.long, name)
			}
			if !ok {
				return nil, true, true
			}
			if opt.valued && !glued {
				i++
			}
		default:
			for k := 1; k < len(text); k++ {
				if strings.IndexByte(spec.valued, text[k]) >= 0 {
					if k == len(text)-1 {
						i++
					}
					break
				}
				if strings.IndexByte(spec.switches, text[k]) < 0 {
					return nil, true, true
				}
			}
		}
	}
	rest = rest[min(i, len(rest)):]
	sep := slices.IndexFunc(rest, func(w string) bool { return strings.HasPrefix(removeQuotes(w), ":::") })
	template, inputs := rest, []string(nil)
	if sep >= 0 {
		template, inputs = rest[:sep], rest[sep:]
	}
	replacement := slices.ContainsFunc(template, replacementString.MatchString)
	onLine := len(inputs) > 0 && removeQuotes(inputs[0]) == ":::" && !slices.ContainsFunc(inputs[1:], func(w string) bool { return strings.HasPrefix(removeQuotes(w), ":::") })
	bare := len(template) == 0 || replacement && strings.HasPrefix(removeQuotes(template[0]), "{")
	// parallel joins its command's words and hands them to a shell, so a quoted word is a line of its own (`parallel 'git push origin main' ::: 1`): the words are read with their quotes off.
	// Arguments from a `::::` file or crossed `:::` groups are unread whatever the command (`parallel sort ::: -o ::: /etc/x` runs `sort -o /etc/x`); from the input, only a bare call is.
	if !onLine {
		if bare || len(inputs) > 0 {
			return nil, true, true
		}
		return []string{lineOf(template)}, false, true
	}
	// The lines are built once each and read again by every rail, so how many and how long is bounded (maxParallelLines, maxParallelBytes): past the bound the call is unread, as one whose
	// lines are not on the line, and asks.
	if len(inputs)-1 > maxParallelLines {
		return nil, true, true
	}
	joined, total, limit := lineOf(template), 0, maxParallelBytes
	if budget != nil {
		limit = min(limit, *budget)
	}
	slots := len(replacementString.FindAllStringIndex(joined, -1))
	for _, arg := range inputs[1:] {
		// The length is counted before the line is built, so a long argument behind many replacement strings is never built.
		if total += len(joined) + 1 + max(slots, 1)*len(arg); total > limit {
			if budget != nil {
				*budget = -1
			}
			return nil, true, true
		}
		switch {
		case len(template) == 0:
			lines = append(lines, removeQuotes(arg))
		case replacement:
			lines = append(lines, replacementString.ReplaceAllLiteralString(joined, removeQuotes(arg)))
		default:
			lines = append(lines, joined+" "+arg)
		}
	}
	if budget != nil {
		*budget -= total
	}
	return lines, false, true
}

// maxParallelLines and maxParallelBytes bound what parallelLines builds: a `:::` list longer, or lines longer together, are not read and the call asks.
const (
	maxParallelLines = 256
	maxParallelBytes = 16 << 10
)

// operandLines are the command lines sg and sem are given as their operands: `sg GROUP 'LINE'` hands its command to /bin/sh (its `-c` form is commandFlagWrappers'), and sem (parallel's
// semaphore mode) joins its command's words and hands them to a shell as parallel does, so a single quoted operand is a line, not a program's name (`sem 'git push origin main'`). The first
// one is read: a later sg or sem is inside its line, read in turn.
func operandLines(words []string) []string {
	for i, word := range words {
		switch strings.ToLower(commandWord(removeQuotes(word))) {
		case "sg":
			rest := words[i+1:]
			if len(rest) > 0 && removeQuotes(rest[0]) == "-" {
				rest = rest[1:]
			}
			if len(rest) > 1 && removeQuotes(rest[1]) != "-c" {
				return []string{lineOf(rest[1:])}
			}
		case "sem":
			rest := words[i+1:]
			at, known := feederCommand("parallel", rest)
			if known && at < len(rest) {
				return []string{lineOf(rest[at:])}
			}
			if !known {
				// An option the spec does not carry may take the next word (`sem --joblog /tmp/j 'cp a /etc/x'`), so every word that is no option is read as the line it may be.
				var lines []string
				for _, word := range rest {
					if text := removeQuotes(word); !strings.HasPrefix(text, "-") {
						lines = append(lines, text)
					}
				}
				return lines
			}
		}
	}
	return nil
}
