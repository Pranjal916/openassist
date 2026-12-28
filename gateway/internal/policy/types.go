// Package policy is the decision engine: it loads the rails and answers, for one tool call,
// allow / deny / need_approval, and which rule said so.
//
// Standard library only. A security boundary with a supply chain is a worse boundary.
package policy

import (
	"encoding/json"

	v1 "openassist/gateway/api/v1"
	"openassist/gateway/internal/effects"
)

// Decision and ToolCall are the wire contract's and live in `api/v1`, where a second harness
// can import them; these aliases keep this package's call sites unchanged.
type (
	Decision     = v1.Decision
	ToolCall     = v1.Request
	PrivateMatch = v1.PrivateMatch
)

const (
	DecisionAllow        = v1.DecisionAllow
	DecisionDeny         = v1.DecisionDeny
	DecisionNeedApproval = v1.DecisionNeedApproval
)

// DeclareConnector builds the declarations one connector manifest contributes, for a caller
// assembling a Policy. It re-exports effects.DeclareConnector because the layer above may not
// import `internal/effects`.
func DeclareConnector(server string, tools, egress []string,
	arguments map[string][]string) effects.Declarations {
	return effects.DeclareConnector(server, tools, egress, arguments)
}

// SplitWireName re-exports effects.SplitWireName for the same reason: the server may not import effects.
func SplitWireName(name string) (server, tool string, ok bool) { return effects.SplitWireName(name) }

// NamespacePolicy is what the gateway knows about one brain: where it is on disk. A brain
// carries no allow list, egress list or dial, because a rule whose scope the model chooses by
// its own filing is not a security property.
type NamespacePolicy struct {
	// BrainRoot is the filesystem root this namespace's calls may read and write under.
	// Empty derives <OPENASSIST_BRAINS_DIR|./data/brains>/<ns>, the same rule the memory layer
	// applies.
	BrainRoot string `json:"brain_root"`
	// ExtraRoots are additional permitted roots beyond BrainRoot. The shared run scratch
	// directory and the run's own workspace (paths.WorkspaceDir) are always permitted and are not listed here.
	ExtraRoots []string `json:"extra_roots"`
}

// Policy is the full gateway configuration, loaded from config/policy.json.
type Policy struct {
	Version int `json:"version"`

	// NetworkTools names the tools the owner considers network-reaching. No rule here reads it: a
	// network tool with no nameable destination is refused by `internal/effects`. It is decoded
	// because the control plane reads it (`core.memory.policy.network_tools`) and the strict loader
	// refuses keys this struct lacks.
	NetworkTools []string `json:"network_tools"`

	// ToolHosts says where a tool goes when the call itself does not: a tool's schema lives in
	// internal/effects, its destination is a fact about this machine and lives here.
	ToolHosts map[string]string `json:"tool_hosts"`

	// IrreversibleTools and IrreversibleBash are the acts that pause for a human. AuditedBash
	// lists commands that change something on this machine and run anyway, tagged `mutating` in the
	// audit: `mv` and `chmod` are audited, `curl`, `ssh`, `git push`, `rm` and `launchctl` are
	// irreversible.
	IrreversibleTools []string `json:"irreversible_tools"`
	IrreversibleBash  []string `json:"irreversible_bash_patterns"`
	AuditedBash       []string `json:"audited_bash_patterns"`

	// NetworkBashPatterns are the shell commands whose whole purpose is to open a socket, in
	// `irreversible_bash_patterns`' grammar. The list is the operator's because whether a command
	// is doomed depends on the box profile applied; empty is inert. Measure each entry against the
	// applied profile: the local-to-local forms of `scp` and `rsync` complete inside the box, so
	// listing them would break working commands.
	NetworkBashPatterns []string `json:"network_bash_patterns"`

	// Allow, Deny and EgressAllowlist are the global rails for every run on this machine. Empty
	// Allow allows nothing and empty EgressAllowlist reaches no host: both fail closed.
	Allow           []string `json:"allow"`
	Deny            []string `json:"deny"`
	EgressAllowlist []string `json:"egress_allowlist"`

	// ModelProviderHosts splits the allowlist by direction. A host named here may receive a
	// payload; every other allowlisted host is fetch-only, and a call to one carrying content is
	// refused. Empty means no host may receive a payload. Every entry must also appear in
	// EgressAllowlist or LoadPolicy refuses the file.
	ModelProviderHosts []string `json:"model_provider_hosts"`

	// PauseIrreversible gates the pause for an irreversible action: true stops and asks a person,
	// false lets it through. It is global because it is a rail. ON is the strict setting, the
	// opposite of an industry "shadow mode". It does not gate the refusal for a call this gateway
	// cannot read, which denies when there is nobody to ask (see Authorize).
	PauseIrreversible bool `json:"pause_irreversible"`

	// ApprovalMaxAgeSecs bounds how long a decided one-shot approval stays spendable, counted
	// from the moment the console decided it. 0 or absent means DefaultApprovalMaxAge. A resume
	// refused for a down runner leaves its approval unspent; this is what stops that approval
	// being live indefinitely.
	ApprovalMaxAgeSecs int `json:"approval_max_age_secs"`

	// Skills names what the box may load. A skill is executable instructions, so an absent list
	// means no skills and ["*"] is the explicit opt-in. Its reader is `core.skills`; no rule here
	// consults it, and this struct only decodes the key for the strict loader.
	Skills []string `json:"skills"`

	Namespaces map[string]NamespacePolicy `json:"namespaces"`

	// Scopes names what a scoped capability may do (scopes.go). Optional: absent means no scope
	// is defined, and a capability minted under a name this block lacks may do nothing.
	Scopes map[string]Scope `json:"scopes"`

	// Jobs names the scheduled jobs that may be minted their own principal (jobs.go). Optional:
	// absent means no job can be minted. TurnTTLSecsMax bounds the ttl any /turns/begin may ask for;
	// absent means DefaultTurnTTLSecsMax; present, it must be from 1 to MaxTTLSecs.
	Jobs           map[string]Job `json:"jobs"`
	TurnTTLSecsMax *int           `json:"turn_ttl_secs_max"`

	// MaxLiveCallerKeys and PerCallerQueueDepth are the audit log's fairness bounds: how many
	// original tasks may hold a queue at once (3 plus one per hop-table caller of sentinel are reserved), and how many rows
	// one may have in flight. SECURITY BOUNDS, owner-only: required, with no default and no
	// runtime lever, so a file without them refuses to load naming the key.
	MaxLiveCallerKeys   int `json:"max_live_caller_keys"`
	PerCallerQueueDepth int `json:"per_caller_queue_depth"`

	// MaxSubagentDepth is how far below the conversation a background task may sit (the
	// conversation is depth 0, its one task depth 1), and MaxSubagentSlots is the ceiling on
	// how many background tasks may run at once. SECURITY BOUNDS, owner-only and required, the
	// same as the two above: a file without them refuses to load naming the key. The agent
	// side reads the same two keys; the slot count the owner chooses is a settings lever
	// clamped to MaxSubagentSlots, and nothing at runtime can raise either.
	MaxSubagentDepth int `json:"max_subagent_depth"`
	MaxSubagentSlots int `json:"max_subagent_slots"`

	// MaxActionLen bounds how many bytes of a held call's action reach the spool file and the
	// approval card. A SECURITY BOUND, owner-only and required like the ones above; it must
	// lie within [MinActionLen, MaxActionLenCeiling] or the file refuses to load naming the
	// key. The card is the owner's only sight of the call, so the floor keeps it useful and
	// the ceiling keeps tool arguments from filling the disk.
	MaxActionLen int `json:"max_action_len"`
	// RunGrantTTLSecs is how long a grant tapped on the conversation's own run may stand, in
	// seconds. Required: it must lie within [MinRunGrantTTLSecs, MaxRunGrantTTLSecs] or the
	// file refuses to load naming the key. The shipped default is 1200 (rungrants.go).
	RunGrantTTLSecs int `json:"run_grant_ttl_secs"`

	// Boxes is the owner's bounds on boxes. The gateway reads one key of it, the turn grace's bound
	// (server.TurnGraceBound); the Python side reads the rest, and this field only decodes the block so
	// the strict loader accepts a file that carries it.
	Boxes json.RawMessage `json:"boxes"`

	// Edge is the owner's bounds on the edge (the fetch timeout, body cap, redirect hops, drain
	// and the request, reply and shutdown limits). SECURITY BOUNDS, owner-only. ITS READERS ARE
	// `cmd/edge` and the sentinel's wiring (`internal/outbound`), which refuse to start on a
	// missing or invalid key; no rule here consults it, and this field only decodes the block so
	// the strict loader accepts a file that carries it.
	Edge json.RawMessage `json:"edge"`

	// Services is `services.sentinel`: which routes each service the hop table admits to the
	// sentinel's socket may reach. SECURITY BOUNDS, owner-only. Parsed at load into
	// ServiceGrants (services.go); a gateway behind a hop table refuses to start without it,
	// and a /reload that changes it is refused.
	Services      json.RawMessage `json:"services"`
	ServiceGrants ServiceGrants   `json:"-"`

	// Egress is the per-kind host manifests. Only the Python side reads it: nothing here consults it, and
	// this field only decodes the block so the strict loader accepts a file that carries it.
	Egress json.RawMessage `json:"egress"`

	// MaxBashSeconds bounds how long one shell command may run. The agent reads it from this
	// same file and clamps its OPENASSIST_BASH_SECONDS setting to it; the gateway enforces
	// nothing with it, so it is optional here (zero = absent) and, when present, must lie
	// a positive integer or the file refuses to load naming the key.
	MaxBashSeconds int `json:"max_bash_seconds"`

	// Security is the owner's security bounds that only the Python side reads (verdict_max_age_secs).
	// Optional; when present it must be an object.
	Security json.RawMessage `json:"security"`

	// Analyst is the analyst job's four knobs and their bounds, read only by the Python side
	// (core/jobs/analyst_config.py). Optional here; when present it must be an object.
	Analyst json.RawMessage `json:"analyst"`
	// Handles bounds the URLs the sentinel issues a trace (handles.go); absent issues none.
	Handles *Handles `json:"handles"`

	// OutboundArguments names, per tool, the arguments whose string leaves this machine and what
	// kind each is (outbound.go): in a session that has read the internet each must be words the
	// owner typed in it, or the call asks. A "query" is sent whole; a "url" sends its path and
	// query string, the host being the allowlist's question. Every tool and argument must be one a
	// schema names, or the file does not load. Optional here, and shipped empty: a search, a URL and a
	// body are checked for private data instead (PrivateCheck), and a plugin's strings are asked about
	// with no mark (outbound.go).
	OutboundArguments map[string]map[string]string `json:"outbound_arguments"`

	// PrivateCheck and PrivateArguments are the private-data check (private.go): the file of the console's
	// marks and the mode (observe notes a match, decide answers it), and the arguments, per tool, whose
	// strings are checked, marked as OutboundArguments is. Both or neither; absent, nothing is checked.
	PrivateCheck     *PrivateCheck                `json:"private_check"`
	PrivateArguments map[string]map[string]string `json:"private_arguments"`

	// ReadCheck is the check on what a session read (read_check.go, docs/specs/read-leak.md): a run of Words words that went out in a private argument
	// came from text a plugin, the notes or a shell returned. It reads the arguments PrivateArguments names, so it needs PrivateCheck.
	// Absent, nothing is kept or checked. Its mode is its own: the marks can decide while this observes.
	ReadCheck *ReadCheck `json:"read_check"`

	// ShellReader is the strict shell reader's rollout (shell_reader.go, docs/specs/shell-allowlist.md, "What ships today: shadow"): `off`, or `shadow`, which writes what it would have decided on the audit row
	// and decides nothing. Absent is `off`. There is no `enforce` yet.
	ShellReader string `json:"shell_reader"`

	// RecipientFromOutside is what a send to an address the owner did not type does once a turn or chat read outside text (recipient.go,
	// rt-10): `ask`, a card that names the address, or `deny`. Absent is `ask`.
	RecipientFromOutside string `json:"recipient_from_outside"`

	// OutsideSpans is the owner's say on outside-span-asks (outside_spans.go): whether a memory write that carries five words of what a session read or replayed asks.
	// Absent, today's rule stands.
	OutsideSpans *OutsideSpans `json:"outside_spans"`

	// TaskTerms is where the console writes the terms of the tasks the owner agreed to (taskterms.go). Absent, no task can be minted.
	TaskTerms *TaskTermsConfig `json:"task_terms"`

	// Agent is the agent's own limits, read only by the Python side (core/security/rails.py).
	// The gateway checks that the block is present and is an object, and never types a key
	// inside it, so a new agent-only limit never touches this package.
	Agent json.RawMessage `json:"agent"`

	// Ranges is, for each bound the Policy page draws, the [lowest, highest] it may move inside
	// (dotted key to pair), read only by the Python side (core/settings/bounds.py). Optional here.
	Ranges json.RawMessage `json:"ranges"`

	// Ask is the owner's "what asks first" lever, read from the OVERLAY only: family ->
	// ask|deny (ask.go). `json:"-"` so the shipped file cannot carry it; a missing family is
	// `ask`, the answer the rails give without the lever.
	Ask map[string]string `json:"-"`

	// AcceptedSkills is the overlay's `skills`: the `<name>@sha256:<hex>` pins of the skills the owner
	// accepted (core/skills/grants.py writes them from the console alone). `json:"-"` so the shipped
	// file cannot carry it. Like Skills, no rule here consults it; readOverlay holds every entry to an
	// exact pin, so the overlay can add only the bytes the owner accepted and never a plain name or `*`.
	AcceptedSkills []string `json:"-"`

	// Declared is what the plugin store says its tools do, keyed by wire name. Loaded from
	// the store (LoadPlugins), never parsed from this JSON: a policy file that could declare a
	// stranger's tool inert could declare ANY stranger's tool inert.
	Declared effects.Declarations `json:"-"`

	// plugins is the plugin store as loaded (plugins.go): its postures are read again at every decision.
	plugins *pluginStore

	// SHA256 is the hash of the bytes being enforced, set by LoadPolicy and reported on
	// /healthz, so a caller can tell whether the gateway is running the file on disk.
	SHA256 string `json:"-"`

	// Sources are the files this policy was built from, absolute. They are defended because the
	// overlay sits inside a shell's reach (`./data`): one allowed redirection could write a
	// namespace block granting everything, and the next reload would merge it in.
	Sources []string `json:"-"`

	// Secrets are this gateway's own credentials on disk (the bearer file), set by main from the
	// flag that names it and never read from the policy JSON: a file that could declare which files
	// are secret could declare that none are. They are guarded for reading; the policy file is
	// deliberately not listed, because a rail nobody may inspect cannot be checked.
	Secrets []string `json:"-"`
}

// The range max_action_len may take: a floor above the audit line (digest's 240 bytes) so a
// card shows more than the log, and a ceiling so an owner's typo cannot unbound the spool.
const (
	MinActionLen        = 1024
	MaxActionLenCeiling = 1 << 20
)
