package shell

import "strings"

// ARITHMETIC ASSIGNS. `let PATH=0`, `(( PATH = 0 ))` and `echo $(( PATH = 0 ))` set PATH in the current shell (to a number, which is still a directory
// name relative to the working directory). The parser finds each such expression, and the walk reads it as the `let` it is (parse.go).

// arithmeticAssigns reports whether an expression assigns to a variable this gateway will not let change unattended: `=`, a compound assignment
// (`+=`, `<<=`, …), `++` or `--`, whose target is a watched name or a computed one (`$a = 0` is `PATH = 0` when a is PATH). Whatever the shell
// would do with the rest of the expression, only the target matters, so this reads operators and the name beside them and nothing else.
func arithmeticAssigns(expr string) bool { return assignsIn(expr, true) }

// assignsWatched is arithmeticAssigns for text that is only SOMETIMES arithmetic, where a computed target would flag the ordinary: `[ $a = $b ]` is a
// comparison and `x=$k=$v` a string. Only a watched name written out counts, and `$PATH`, the value, is not the name.
func assignsWatched(expr string) bool { return assignsIn(expr, false) }

func assignsIn(expr string, computed bool) bool {
	expr = quoteRemoval.Replace(expr)
	for i := 0; i < len(expr); i++ {
		n := assignmentOperatorAt(expr, i)
		if n == 0 {
			continue
		}
		if riskyTargetBefore(expr[:i], computed) {
			return true
		}
		if op := expr[i : i+n]; (op == "++" || op == "--") && riskyTargetAfter(expr[i+n:], computed) {
			return true
		}
		i += n - 1
	}
	return false
}

// arithmeticAssignments are the operators that assign, longest first. A bare `=` is one only when it is not half of `==`, `!=`, `<=` or `>=`.
var arithmeticAssignments = []string{"<<=", ">>=", "+=", "-=", "*=", "/=", "%=", "&=", "^=", "|=", "++", "--"}

// assignmentOperatorAt is the length of the assigning operator at expr[i], or 0.
func assignmentOperatorAt(expr string, i int) int {
	for _, op := range arithmeticAssignments {
		if strings.HasPrefix(expr[i:], op) {
			return len(op)
		}
	}
	if expr[i] == '=' && !strings.HasPrefix(expr[i:], "==") && (i == 0 || !strings.ContainsRune("=!<>", rune(expr[i-1]))) {
		return 1
	}
	return 0
}

func isNameRune(c byte) bool {
	return c == '_' || c >= '0' && c <= '9' || c >= 'a' && c <= 'z' || c >= 'A' && c <= 'Z'
}

// maxSubscript is the longest array subscript riskyTargetBefore reads back through, so a run of `]=` costs its length and not its square.
const maxSubscript = 512

// riskyTargetBefore reads the name that ends `before` (an array subscript dropped): a closing `)`, `}` or backtick means the name is an expansion.
func riskyTargetBefore(before string, computed bool) bool {
	before = strings.TrimRight(before, " \t\n")
	if strings.HasSuffix(before, "]") {
		// A subscript is read back to its `[` within maxSubscript bytes; one that is longer, or has none, is not a name this can read.
		depth, found := 0, false
		for i := len(before) - 1; i >= 0 && i >= len(before)-maxSubscript; i-- {
			if before[i] == ']' {
				depth++
			} else if before[i] == '[' {
				if depth--; depth == 0 {
					before, found = before[:i], true
					break
				}
			}
		}
		if !found {
			return true
		}
	}
	if before == "" {
		return false
	}
	if last := before[len(before)-1]; !isNameRune(last) {
		return computed && strings.IndexByte(")}`", last) >= 0
	}
	start := len(before)
	for start > 0 && isNameRune(before[start-1]) {
		start--
	}
	if start > 0 && before[start-1] == '$' {
		return computed
	}
	return isDangerousEnvVar(before[start:])
}

// riskyTargetAfter reads the name a prefix `++` or `--` is followed by.
func riskyTargetAfter(after string, computed bool) bool {
	after = strings.TrimLeft(after, " \t\n")
	if after == "" {
		return false
	}
	if after[0] == '$' {
		return computed
	}
	end := 0
	for end < len(after) && isNameRune(after[end]) {
		end++
	}
	return isDangerousEnvVar(after[:end])
}

// ARITHMETIC IS EVALUATED IN MORE PLACES THAN `((`. An array subscript is (`a[PATH=0]=1`, `read a[PATH=0]`, `printf -v 'a[PATH=0]'`, `[ -v 'a[PATH=0]' ]`,
// `${a[PATH=0]}`, `declare -n r='a[PATH=0]'; r=1`), so is a `$[…]`, the offset and length of `${x:PATH=0}`, an operand of `[[ x -eq PATH=0 ]]`, and the value
// given to an integer variable (`declare -i n; n='PATH=0'`). Each assigns, and `${PATH:=/e}` and `${PATH=/e}` assign when PATH is unset, which
// `unset PATH` makes it. None is told apart from text that only looks like one without knowing the shell's state, so a watched name written out
// beside an assigning operator in one of these places is a change, and a computed one is read only where it is a name (arithmeticAssigns).

// bracketsAssign reports whether any `[…]` span of the segment, quoted or not, assigns to a watched name. Only a span's outermost brackets are read,
// flat, so a deep nest costs no more than its length; an unclosed one runs to the end. The `[[` of a test is no span.
func bracketsAssign(segment string) bool {
	depth, start := 0, 0
	for i := 0; i < len(segment); i++ {
		switch segment[i] {
		case '[':
			// The keyword `[[` opens a test, not a subscript: what is inside is read as the words of a test (doubleBracketAssigns), and its `]]`,
			// met at depth zero, closes nothing.
			if i+1 < len(segment) && segment[i+1] == '[' && (i == 0 || strings.IndexByte(" \t\n;&|(", segment[i-1]) >= 0) {
				i++
				continue
			}
			if depth == 0 {
				start = i + 1
			}
			depth++
		case ']':
			if depth > 0 {
				if depth--; depth == 0 && assignsWatched(segment[start:i]) {
					return true
				}
			}
		}
	}
	return depth > 0 && assignsWatched(segment[start:])
}

// arithmeticComparators are the operators of `[[` whose operands are arithmetic expressions.
var arithmeticComparators = map[string]bool{"-eq": true, "-ne": true, "-lt": true, "-le": true, "-gt": true, "-ge": true}

// doubleBracketAssigns reports whether an operand of an arithmetic comparison in `[[ … ]]` assigns: `[[ 1 -eq PATH=0 ]]` sets PATH, and `[`/`test`
// (which read a number) do not.
func doubleBracketAssigns(words []string) bool {
	for i, word := range words {
		if !arithmeticComparators[quoteRemoval.Replace(word)] {
			continue
		}
		if i > 0 && arithmeticAssigns(words[i-1]) || i+1 < len(words) && arithmeticAssigns(words[i+1]) {
			return true
		}
	}
	return false
}

// valueAssigns reports whether the value of an assignment word is arithmetic that assigns a watched name, which an integer variable makes it
// (`declare -i n; n='PATH=0'`). A plain string variable given the same text is flagged too: telling them apart needs the shell's state.
func valueAssigns(word string) bool {
	_, value, ok := cutAssignment(word)
	return ok && assignsWatched(value)
}
