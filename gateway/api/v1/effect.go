// Package v1 is the gateway's wire contract: what a caller says it is about to do, and what
// the gateway answers. It holds types and the few pure helpers both sides must compute alike
// (Request.Budget, UnknownEffect), with no policy and no I/O, so any process in any language
// can be held to it and nothing here can drift from a rule.
//
// The gateway answers with the effects it derived from the call (Response.Effects), and the
// rules read those typed fields instead of guessing at a key name. Scanning arguments for
// names a rule recognises only sees what somebody listed, and what it does not see reaches
// `allowed` with no rule having run: a path under `notebook_path`, a command under `cmd`, a
// URL under `Url`, a secret in a query string. A derived effect cannot be silent that way,
// because a call the gateway cannot read comes back as an Unknown effect, never as none.
package v1

// Kind is what an effect does to the world outside this process.
type Kind string

const (
	// KindNone is a call with no effect outside the process, such as a todo update or a
	// search of memory. It is a claim, not a default.
	KindNone Kind = "none"
	// KindFsRead reads a path. Containment applies to it, and outside the run's roots it is
	// refused, never held.
	KindFsRead Kind = "fs_read"
	// KindFsWrite creates, overwrites, deletes or moves a path.
	KindFsWrite Kind = "fs_write"
	// KindNet reaches a host. The only effect that can carry content off this machine.
	KindNet Kind = "net"
	// KindExec runs a program.
	KindExec Kind = "exec"
)

// Certainty says whether the effect is known or merely suspected.
//
// A classifier that cannot resolve a shell redirect's target, or a tool nobody has described,
// must report Unknown rather than leave the effect out, because an effect left out reads as
// "no effect found". The engine holds a call with an Unknown effect for a human, and refuses
// it when nobody can be asked. Not being able to see what a call will do is a reason to ask,
// never a reason to allow.
type Certainty string

const (
	Exact   Certainty = "exact"
	Unknown Certainty = "unknown"
)

// Base names what a non-absolute path is measured from. See Effect.RelativeTo.
type Base string

const (
	// BaseAbsolute means the path is already absolute and nothing is resolved.
	BaseAbsolute Base = ""
	// BaseBrain is a note path, resolved under a brain's root: the run's own, or the one
	// Effect.Namespace names.
	BaseBrain Base = "brain"
	// BaseCwd is a path resolved under the working directory the call runs in.
	BaseCwd Base = "cwd"
)

// Mode distinguishes writes that have a road back from writes that do not.
type Mode string

const (
	// ModeNone is the zero value: an effect that is not a write, or a write whose mode this
	// gateway has not said. It is named so AllModes and schema.json enumerate it; a schema
	// that omits the empty value refuses the commonest effect there is.
	ModeNone      Mode = ""
	ModeCreate    Mode = "create"
	ModeOverwrite Mode = "overwrite"
	ModeDelete    Mode = "delete"
	ModeMove      Mode = "move"
)

// Effect is one thing a tool call will do. A call may have several: a move has a source and
// a destination, a shell line may write two files and reach a host.
type Effect struct {
	Kind      Kind      `json:"kind"`
	Certainty Certainty `json:"certainty"`
	// Why is required when Certainty is Unknown, and is shown to the human who is asked
	// about the call. "This might do something" is not a question anybody can answer; "the
	// redirect target is a variable this gateway cannot resolve" is.
	Why string `json:"why,omitempty"`

	// Path is the file an fs_read or fs_write touches. RelativeTo says what a path that is
	// not absolute is measured from, because the two answers differ:
	// `Write(file_path="Life/note.md")` addresses the brain, since the memory layer resolves
	// note paths against the namespace root, while `echo hi > out.txt` in a shell addresses
	// the run's working directory.
	//
	// RelativeTo is set by the gateway from the tool's schema, never by a caller. A shell write
	// target whose base cannot be established is Unknown, not guessed.
	Path       string `json:"path,omitempty"`
	RelativeTo Base   `json:"relative_to,omitempty"`
	Mode       Mode   `json:"mode,omitempty"`

	// Namespace says which granted brain a `relative_to:brain` path is under. Empty means
	// the run's own, which is every case but one: `move_note` takes a `to_ns`, and the memory
	// layer resolves its destination under that brain, so the gateway must resolve it under
	// the same root or containment would report a path inside the run's own brain.
	//
	// It is a name, resolved here to a root, and refused when it is not a brain this run was
	// granted. A caller supplying a root would be choosing its own containment.
	Namespace string `json:"namespace,omitempty"`

	// URL is the full destination of a net effect, query string included. The query is part
	// of the request that leaves this machine, so a rule that reads only the host cannot
	// see a secret parked in it.
	URL    string `json:"url,omitempty"`
	Method string `json:"method,omitempty"`
	// Sends is true when this call carries content out rather than only asking for content
	// back: a body, or a query string or path that carries content. SendField names what
	// carried it, for the refusal text.
	Sends     bool   `json:"sends,omitempty"`
	SendField string `json:"send_field,omitempty"`
	// Cred names a credential by reference ("connector/gmail"), never a secret: this struct
	// is logged, rendered on approval cards and crosses a socket.
	Cred string `json:"cred,omitempty"`

	// Argv is what an exec effect runs: for a shell call one element, the whole command line.
	// Cwd is the working directory the call stated.
	Argv []string `json:"argv,omitempty"`
	Cwd  string   `json:"cwd,omitempty"`
}

// IsUnknown reports whether this effect is one the gateway could not resolve.
func (e Effect) IsUnknown() bool { return e.Certainty == Unknown }

// UnknownEffect builds the value that means "I could not tell what this does". Use it rather
// than a literal so `Why` cannot be forgotten: an Unknown with no reason produces a refusal
// nobody can act on.
func UnknownEffect(kind Kind, why string) Effect {
	if why == "" {
		why = "this gateway could not determine what the call would do"
	}
	return Effect{Kind: kind, Certainty: Unknown, Why: why}
}

// NoEffect is the claim that a call touches nothing outside the process.
func NoEffect() Effect { return Effect{Kind: KindNone, Certainty: Exact} }
