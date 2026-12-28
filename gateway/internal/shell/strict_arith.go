package shell

import (
	"regexp"

	"mvdan.cc/sh/v3/syntax"
)

// ARITHMETIC (docs/specs/shell-allowlist.md, "Arithmetic"). `$((…))`, `((…))`, `let`, a subscript, an offset and `[[ a -eq b ]]` evaluate their words as expressions, and a name in an expression is evaluated again
// as one: `x='a[$(cmd)]'; echo $((x))` runs cmd. So an expression is read when every name in it is unbound on the line or bound only to integers (a literal integer, another
// arithmetic result, a `for` over integers, `${#x}`, `$?`, and the three command forms that print one number). A name bound any other way pauses, the line is told to use a number.

var integerLiteral = regexp.MustCompile(`^(0[xX][0-9a-fA-F]+|[0-9]+(#[0-9a-zA-Z@_]+)?)$`)

// arith reads an arithmetic expression: the names it reads are checked once the pass has seen every binding (checkArithNames), the names it assigns are bound to integers.
func (r *strictReader) arith(e syntax.ArithmExpr) {
	switch x := e.(type) {
	case nil:
	case *syntax.BinaryArithm:
		if assignsArith(x.Op) {
			r.arithTarget(x.X)
		} else {
			r.arith(x.X)
		}
		r.arith(x.Y)
	case *syntax.UnaryArithm:
		if x.Op == syntax.Inc || x.Op == syntax.Dec {
			r.arithTarget(x.X)
		} else {
			r.arith(x.X)
		}
	case *syntax.ParenArithm:
		r.arith(x.X)
	case *syntax.Word:
		r.arithWord(x)
	default:
		r.bounce(ReasonArithName, "")
	}
}

func assignsArith(op syntax.BinAritOperator) bool {
	switch op {
	case syntax.Assgn, syntax.AddAssgn, syntax.SubAssgn, syntax.MulAssgn, syntax.QuoAssgn, syntax.RemAssgn,
		syntax.AndAssgn, syntax.OrAssgn, syntax.XorAssgn, syntax.ShlAssgn, syntax.ShrAssgn,
		syntax.AndBoolAssgn, syntax.OrBoolAssgn, syntax.XorBoolAssgn, syntax.PowAssgn:
		return true
	}
	return false
}

// arithTarget is the name an arithmetic assignment sets.
func (r *strictReader) arithTarget(e syntax.ArithmExpr) {
	if w, ok := e.(*syntax.Word); ok && len(w.Parts) == 1 {
		switch p := w.Parts[0].(type) {
		case *syntax.Lit:
			if isName(p.Value) {
				r.bind(p.Value, false, false, true)
				return
			}
		case *syntax.ParamExp:
			if p.Param != nil && isName(p.Param.Value) && p.Exp == nil {
				r.bind(p.Param.Value, false, false, true)
				r.arith(p.Index)
				return
			}
		}
	}
	r.taint()
	r.bounce(ReasonArithName, "")
}

// arithWord reads one operand of an expression.
func (r *strictReader) arithWord(w *syntax.Word) {
	if len(w.Parts) != 1 {
		r.bounce(ReasonArithName, "")
		return
	}
	switch p := w.Parts[0].(type) {
	case *syntax.Lit:
		switch {
		case integerLiteral.MatchString(p.Value):
		case isName(p.Value):
			r.st.arithNames = append(r.st.arithNames, p.Value)
		default:
			r.bounce(ReasonArithName, "")
		}
	case *syntax.ParamExp:
		switch {
		case p.Length && p.Param != nil && p.Exp == nil && p.Index == nil: // ${#x}
		case p.Param != nil && p.Exp == nil && !p.Excl && !p.Length && p.Slice == nil && p.Repl == nil:
			if intSpecials[p.Param.Value] {
				return
			}
			if !isName(p.Param.Value) {
				r.bounce(ReasonArithName, "") // `$1` is whatever the caller gave
				return
			}
			r.st.arithNames = append(r.st.arithNames, p.Param.Value)
			if idx, ok := p.Index.(*syntax.Word); ok && (idx.Lit() == "@" || idx.Lit() == "*") {
				r.bounce(ReasonArithName, "")
				return
			}
			r.arith(p.Index)
		default:
			r.bounce(ReasonArithName, "")
		}
	case *syntax.ArithmExp:
		r.arith(p.X)
	case *syntax.CmdSubst:
		r.sub(p.Stmts)
		if !integerCommand(p.Stmts) {
			r.bounce(ReasonArithName, "")
		}
	default:
		r.bounce(ReasonArithName, "")
	}
}

// checkArithNames settles the names expressions read against every binding the pass found: unbound is the environment's, and bound only to integers is an integer.
func (r *strictReader) checkArithNames() {
	for _, name := range r.st.arithNames {
		if site := r.st.sites[name]; site != nil && site.ints != site.n {
			r.bounce(ReasonArithName, "")
			return
		}
	}
}

// test reads a `[[ … ]]`: the numeric comparisons evaluate their operands as arithmetic, `-v` and `-R` take a variable name that is evaluated as a reference.
func (r *strictReader) test(e syntax.TestExpr) {
	switch x := e.(type) {
	case nil:
	case *syntax.BinaryTest:
		switch x.Op {
		case syntax.TsEql, syntax.TsNeq, syntax.TsLeq, syntax.TsGeq, syntax.TsLss, syntax.TsGtr:
			for _, side := range []syntax.TestExpr{x.X, x.Y} {
				if w, ok := side.(*syntax.Word); ok {
					r.arithWord(w)
				} else {
					r.test(side)
				}
			}
		default:
			r.test(x.X)
			r.test(x.Y)
		}
	case *syntax.UnaryTest:
		if w, ok := x.X.(*syntax.Word); ok && (x.Op == syntax.TsVarSet || x.Op == syntax.TsRefVar) {
			if sw := r.classify(w); !sw.lit || !isName(sw.text) {
				r.bounce(ReasonArithName, "")
			}
			return
		}
		r.test(x.X)
	case *syntax.ParenTest:
		r.test(x.X)
	case *syntax.Word:
		r.scan(x)
	default:
		r.ask(ReasonUnreadable, "")
	}
}
