// Package effects answers what a tool call will do, from the call itself.
//
// A tool's arguments mean what its schema says they mean, so the schema is written down here once
// per tool and deriving an effect is a lookup, not a search through key lists that can only see
// what somebody listed (a path under `notebook_path`, a command under `cmd`, a URL under `Url`, a
// secret in a query string). A tool this package does not know is reported Unknown, and the
// engine holds it for a human.
//
// Standard library plus the contract, the shell classifier and digest. No policy: this says what
// a call does, never whether it may.
package effects

import v1 "openassist/gateway/api/v1"

// spec is one tool's schema, in the only terms this package cares about: which argument
// carries a path, which carries a destination, which carries content that leaves.
type spec struct {
	kind v1.Kind
	mode v1.Mode
	// pathArgs are the arguments naming a file, in schema order. Each produces one effect.
	pathArgs []string
	// base says what a relative value in pathArgs (or fixedPath) is measured from.
	base v1.Base
	// fixedPath is the one file this tool ever touches, for a schema with no path argument
	// because there is nothing to choose (`memory_edit_head` means `MEMORY.md`). Unlike
	// `write_note`, whose destination varies per call and so has an empty Path, it gives
	// containment, the irreversible check and the audit ledger a real path to read. Ignored when
	// pathArgs produced an effect.
	fixedPath string
	// nsArgs maps a path argument to the argument naming which brain it is under. Only
	// `move_note` has one: its `to_path` resolves under `to_ns` when the call carries one, as in
	// the memory layer, and under the run's own brain otherwise.
	nsArgs map[string]string
	// globArgs carry a path pattern, not a path (`Glob`'s `pattern`, `Grep`'s `glob`). They
	// address the filesystem as a path does (`../../../.ssh/*`), so they produce a path effect
	// containment can read, resolved under the call's own `path` when it has one and the working
	// directory otherwise.
	globArgs []string
	// urlArg names the destination argument for a net tool.
	urlArg string
	// methodArg names the argument carrying the HTTP verb. Absent, a net call starts as a GET,
	// and is relabelled POST when something in it is content leaving, except a `web_fetch`
	// whose only cargo is its url's query string or path, which stays GET (see netEffects).
	methodArg string
	// payloadArgs are the arguments whose non-empty value is content LEAVING this machine.
	// Only meaningful on a net tool: `edit_note` takes a `body` and goes nowhere.
	payloadArgs []string
	// execArg carries a command line for the shell classifier.
	execArg string
	// otherArgs are the tool's remaining arguments: real, and not effects. They are listed so an
	// argument in none of these lists can be recognised as one the schema does not account for
	// (see unclaimed).
	otherArgs []string
	// disarms are arguments that ask a tool to switch off whatever safety check it declares. They
	// do not belong in otherArgs ("real, and not effects"): this gateway has no containment of
	// its own for the call to lose (a bare host has no OS sandbox, and the cell's network limits
	// belong to the room), so a call naming one cannot be reasoned about here at all.
	disarms []string
}

// builtins is every tool this gateway knows the shape of. The list is closed on purpose: a tool
// that is not here is not assumed harmless and not scanned for familiar-looking keys, it is
// Unknown, so "know nothing, so ask" replaces "find nothing, so allow".
//
// Argument names are the schemas' own, taken from core/agent/specs.py, core/memory/adapters/looptools.py and
// the harness's builtin tool definitions. A wrong name is a tool whose effects are misread: a
// path this table does not name produces no path effect, so containment never runs on it.
// tests/contract/test_effect_table_lockstep.py reconciles these against the schemas the loop
// advertises, in both directions, and reads this file as text, so an entry keeps the `"tool": {`
// shape and `var builtins = map[string]spec{` stays as it is.
var builtins = map[string]spec{
	// ---- the harness's builtins, as the cloud lane spells them
	//
	// Their base is the working directory, not the brain: the harness resolves a relative
	// `file_path` against the directory it was launched in. Declared BaseBrain, the gateway would
	// resolve `../../.ssh/id_rsa` under the namespace root while the CLI resolves it under its
	// cwd, and containment would check the file that will not be opened. The owned lane's note
	// verbs below stay BaseBrain because the memory layer resolves their paths under the
	// namespace root.
	"Read": {kind: v1.KindFsRead, pathArgs: []string{"file_path"}, base: v1.BaseCwd,
		otherArgs: []string{"offset", "limit"}},
	"Glob": {kind: v1.KindFsRead, pathArgs: []string{"path"}, globArgs: []string{"pattern"},
		base: v1.BaseCwd},
	"Grep": {kind: v1.KindFsRead, pathArgs: []string{"path"}, globArgs: []string{"glob"},
		base: v1.BaseCwd,
		otherArgs: []string{"pattern", "type", "output_mode", "head_limit",
			"multiline", "-A", "-B", "-C", "-i", "-n"}},
	"LS": {kind: v1.KindFsRead, pathArgs: []string{"path"}, base: v1.BaseCwd,
		otherArgs: []string{"ignore"}},
	"NotebookRead": {kind: v1.KindFsRead, pathArgs: []string{"notebook_path"},
		base: v1.BaseCwd, otherArgs: []string{"cell_id"}},

	"Write": {kind: v1.KindFsWrite, mode: v1.ModeOverwrite,
		pathArgs: []string{"file_path"}, base: v1.BaseCwd,
		otherArgs: []string{"content"}},
	"Edit": {kind: v1.KindFsWrite, mode: v1.ModeOverwrite,
		pathArgs: []string{"file_path"}, base: v1.BaseCwd,
		otherArgs: []string{"old_string", "new_string", "replace_all"}},
	"NotebookEdit": {kind: v1.KindFsWrite, mode: v1.ModeOverwrite,
		pathArgs: []string{"notebook_path"}, base: v1.BaseCwd,
		otherArgs: []string{"new_source", "cell_id", "cell_type", "edit_mode"}},

	"Bash": shellSpec,
	"bash": shellSpec,

	// `prompt` is not cargo to the URL's host: the harness fetches the page and asks its own
	// model the prompt about what came back, so the prompt goes to the model provider and the
	// host gets a GET. Weighed as a payload, it would make the direction rule refuse every
	// fetch-only host. It is listed because the approval card renders it and the sweep must not
	// call it undeclared. `WebFetch` is on `irreversible_tools`, so a fetch still pauses for a
	// tap.
	"WebFetch": {kind: v1.KindNet, urlArg: "url", otherArgs: []string{"prompt"}},
	// WebSearch names no destination: it takes a query and the harness decides where to send it.
	// Where it goes is a fact about this machine, so it comes from policy's `tool_hosts`; this
	// table is schemas, that file is destinations, and a net call with neither is held.
	"WebSearch": {kind: v1.KindNet, payloadArgs: []string{"query"},
		otherArgs: []string{"allowed_domains", "blocked_domains"}},

	// Meta tools steer this process and reach nothing outside it. Each is listed so that "we
	// decided this is inert" and "nobody has looked at this" are different states.
	"Agent":      {kind: v1.KindNone, otherArgs: []string{"description", "prompt", "subagent_type", "model", "run_in_background", "isolation"}},
	"Task":       {kind: v1.KindNone, otherArgs: []string{"description", "prompt", "subagent_type"}},
	"TodoWrite":  {kind: v1.KindNone, otherArgs: []string{"todos"}},
	"ToolSearch": {kind: v1.KindNone, otherArgs: []string{"query", "max_results"}},
	"Skill":      {kind: v1.KindNone, otherArgs: []string{"skill", "args", "name"}},

	// ---- the owned lane's own tools
	"write_file": {kind: v1.KindFsWrite, mode: v1.ModeOverwrite,
		pathArgs: []string{"path"}, base: v1.BaseBrain, otherArgs: []string{"content"}},
	"read_note": {kind: v1.KindFsRead, pathArgs: []string{"path"}, base: v1.BaseBrain,
		otherArgs: []string{"from", "lines"}},
	"memory_read": {kind: v1.KindFsRead, pathArgs: []string{"path"}, base: v1.BaseBrain,
		otherArgs: []string{"from", "lines"}},
	// `scope` picks the folder's own claims (default) or the episodic index over past
	// conversations: a closed two-value enum, never a URL or a payload. `since` and `until`
	// are ISO dates that narrow the search to a window of time, and `history` lets claims a
	// later one superseded be found: filters on the folder's own claims, never a path. `memory_search` is
	// KindNone, so nothing here looks at what it holds.
	"memory_search":  {kind: v1.KindNone, otherArgs: []string{"query", "limit", "scope", "since", "until", "history"}},
	"search_sources": {kind: v1.KindNone, otherArgs: []string{"query", "source", "limit"}},
	"system_state":   {kind: v1.KindNone},
	// The assistant's own record of given days (`core/agent/history.py`): two dates, never a path, a row or a namespace.
	"history_read": {kind: v1.KindNone, otherArgs: []string{"since", "until"}},
	// A tool output kept earlier in the conversation, returned from its own store by its ref, a page at a
	// time. It reads nothing outside the conversation: `ref` is a run and a tool call id, never a path or a
	// destination, and `offset` and `limit` are character counts.
	"recall_output": {kind: v1.KindNone, otherArgs: []string{"ref", "offset", "limit"}},

	// The note verbs travel the write primitive or custody, so each has a road back; none is
	// effect-free, and containment applies to every one.
	"edit_note": {kind: v1.KindFsWrite, mode: v1.ModeOverwrite,
		pathArgs: []string{"path"}, base: v1.BaseBrain, otherArgs: []string{"body", "why"}},
	"delete_note": {kind: v1.KindFsWrite, mode: v1.ModeDelete,
		pathArgs: []string{"path"}, base: v1.BaseBrain, otherArgs: []string{"why"}},
	"move_note": {kind: v1.KindFsWrite, mode: v1.ModeMove,
		pathArgs: []string{"path", "to_path"}, base: v1.BaseBrain,
		nsArgs:    map[string]string{"to_path": "to_ns"},
		otherArgs: []string{"to_ns", "why"}},
	// `write_note` names no path: it takes `text` and the memory layer picks the file. Declared
	// as a brain write with no path, so containment has nothing to check and the safe-write rail
	// knows the write is happening.
	"write_note": {kind: v1.KindFsWrite, mode: v1.ModeCreate, base: v1.BaseBrain,
		otherArgs: []string{"text"}},
	// `memory_write` names no path either: it appends one claim to today's note (or to a person's
	// file that already exists) through the write primitive.
	"memory_write": {kind: v1.KindFsWrite, mode: v1.ModeCreate, base: v1.BaseBrain,
		otherArgs: []string{"text", "person"}},
	// `memory_edit_head` touches one of two files at the memory folder's root: `MEMORY.md`, the
	// curated head, or `PERSONA.md`, the owner's own prose, named by the call's `file`. `file` is
	// a path argument, so a call naming one, even to escape the brain (`file: "../secrets/x"`),
	// is read and contained like every other path; `fixedPath` covers the ordinary call that
	// sends none, which means `MEMORY.md`. The tool is held (`irreversible_tools` in
	// config/policy.json) and a safe-write tool (`isSafeWriteTool` in policy/classify.go), so a
	// tap is required and `ruleBrainWrite` does not refuse it for reaching the brain's primitive
	// by an unrecognised route.
	"memory_edit_head": {kind: v1.KindFsWrite, mode: v1.ModeOverwrite, base: v1.BaseBrain,
		pathArgs: []string{"file"}, fixedPath: "MEMORY.md",
		otherArgs: []string{"action", "old_text", "new_text"}},

	// The skill loader reads a file, but `name` is a skill's name that the skills directory
	// resolves: there is no path in the call for containment to check, and a path effect derived
	// from a name would be a fiction. What may load is `core.skills`'s question, against the
	// policy's own `skills` list.
	"load_skill": {kind: v1.KindNone, otherArgs: []string{"name"}},

	// The search over the plugins' tool names and descriptions, run in the loop on what it already holds: it reads no path, host or file.
	// `query` is the schema's old name for `queries`, still sent by a model copying an earlier conversation, and read the same.
	"tool_search": {kind: v1.KindNone, otherArgs: []string{"queries", "query"}},

	// A background task started from a chat turn. It names no path and reaches nothing: the
	// run it starts is decided call by call like any other, under its own trace, so the
	// spawn itself is audited and inert. `web` is a boolean the room's own spawn reads,
	// `kind` (task or reader) picks the tool set the started run is offered, and `plugin`
	// names the one plugin a reader reads (the room refuses a reader that names none).
	"spawn": {kind: v1.KindNone, otherArgs: []string{"task", "title", "effort", "web", "scope", "kind", "plugin"}},
	// A Heavy group: one question to several read-only helpers at once. Inert as a spawn is; its question is the brief the outside-span
	// and recall rules read, once for the group.
	"heavy": {kind: v1.KindNone, otherArgs: []string{"question"}},
	// join waits on this turn's own background tasks and reads their reports back: no
	// path, host or command, and a task id it is given is checked against the run in core.
	"join": {kind: v1.KindNone, otherArgs: []string{"tasks"}},
	// The levers, read and written. Both touch a row in this machine's own settings store:
	// nothing leaves, nothing outside `./data` moves, and the one change that can cost the owner
	// something (raising a budget cap) pauses on the core side, which alone knows what a cap
	// means.
	"get_settings": {kind: v1.KindNone, otherArgs: []string{"group"}},
	"set_setting":  {kind: v1.KindNone, otherArgs: []string{"key", "value"}},
	// `settings` has its own spec: tools sharing one are each measured against the other's
	// arguments, which is why only the shell spellings share (see shellSpec).
	"settings": {kind: v1.KindNone, otherArgs: []string{"group", "key", "value"}},
	// The model's HTML page, kept in the console's own report store and served only to the signed-in owner under a sandbox CSP: nothing
	// leaves the machine, so it names no path, host or command (`core/proposals/reports.save_page`).
	"save_report": {kind: v1.KindNone, otherArgs: []string{"title", "html"}},
	"create_standing_task": {kind: v1.KindNone,
		otherArgs: []string{"name", "instructions", "every", "at", "max_attempts"}},

	// The owned lane's fetch, which this gateway performs itself. One argument, a url, so there
	// is no body or header a caller can fill (a query string or path inside the url is weighed as
	// cargo, see payload). `WebFetch` above is the cloud lane's, performed by the vendor CLI with
	// no pinned dial and no per-hop re-decision, which is why that one pauses for a tap and this
	// one flows with an audit row.
	"web_fetch": {kind: v1.KindNet, urlArg: "url"},
	// The owned lane's download, also performed here. The model names a source (`github:o/r@ref`, `pypi:name`, `npm:name`) and the
	// loop turns it into the exact https URL this table reads, one GET per file; the gateway is never sent the source string, so `url` is
	// the whole schema (tests/contract/test_effect_table_lockstep.py lists it as computed). Its path is weighed as cargo like a fetch's.
	"fetch_source": {kind: v1.KindNet, urlArg: "url"},
	// The owned lane's search, also performed here. There is no destination argument: the host is
	// `tool_hosts.web_search`, so the query is the only thing a caller fills, and naming it the
	// payload makes every search a send the owner is asked about.
	"web_search": {kind: v1.KindNet, payloadArgs: []string{"query"}},

	// The CVE job's own egress. It POSTs, and the direction rule does not weigh that body: a
	// declared exception, not a gap. The query is assembled below this decision from package
	// names the job holds, so the caller chooses nothing that goes in it. A tool whose body the
	// caller does fill names that argument in payloadArgs and is weighed.
	"cve_lookup": {kind: v1.KindNet, urlArg: "url", otherArgs: []string{"host", "purpose"}},
	// ntfy_post is the audit-chain alert: an outbound write by one scoped job principal to the
	// host `tool_hosts` declares. It is not a model tool and shows no card;
	// policy.jobEgressDecision decides it on the capability's principal, verb and host, and it
	// takes no taint. The message body is not in the ask, only the destination and verb.
	"ntfy_post": {kind: v1.KindNet, urlArg: "url", methodArg: "method", otherArgs: []string{"topic"}},
	// registry_get is the plugin install's one read of the plugin registry's server record: a GET the edge performs and answers
	// with the body, by one scoped job principal, to the host `tool_hosts` declares and a path its job row's pattern admits
	// (policy.jobEgressDecision). It carries nothing out and takes no taint of the owner's.
	"registry_get": {kind: v1.KindNet, urlArg: "url", methodArg: "method"},
	// registry_search is the same job's search of the registry by name: a GET of the server listing whose query is the owner's
	// words, in the one shape the job's row admits (policy.jobEgressDecision), performed by the edge and answered with the body.
	"registry_search": {kind: v1.KindNet, urlArg: "url", methodArg: "method"},
	// npm_get and pypi_get are the same job's reads of a package's latest version, for a pasted line that names none: a GET of one
	// package's record on the host `tool_hosts` declares, on the path its job row admits.
	"npm_get":  {kind: v1.KindNet, urlArg: "url", methodArg: "method"},
	"pypi_get": {kind: v1.KindNet, urlArg: "url", methodArg: "method"},
	// audit_read is the nightly security reader's read of one day of the decision log. It is not
	// a model tool, names no path (the day's file is the console's to find) and goes nowhere;
	// policy.jobReadDecision decides it on the capability's principal, stream and day.
	"audit_read": {kind: v1.KindNone, otherArgs: []string{"stream", "day"}},
}

// shellSpec is what every spelling of a shell looks like. It is one definition because
// `internal/shell` owns the list of names a shell goes by (Derive asks `shell.IsTool` for any
// spelling this table does not carry) and a second list here would drift. Its arguments are the
// union of the harness's `Bash` and this repository's `bash`.
var shellSpec = spec{
	kind: v1.KindExec, execArg: "command",
	otherArgs: []string{"timeout", "description", "run_in_background"},
	disarms:   []string{"dangerouslyDisableSandbox"},
}
