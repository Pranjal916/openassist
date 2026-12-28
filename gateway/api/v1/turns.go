package v1

// The /turns/* wire: a trusted caller mints, ends and checks a capability for one trace, and a
// live capability mints a child.
type (
	// TurnBeginRequest is POST /turns/begin's body: mint a capability for one trace, behind the
	// gateway's own bearer — a trusted caller's act, never a turn's own. The lineage fields are the
	// caller's own say, read off its run row. TTLSeconds overrides capability.DefaultTTL and is
	// clamped to policy.json's turn_ttl_secs_max (3600 s when the key is absent). Scope names an entry
	// of policy.json's `scopes`; a re-mint keeps the trace's scope. Job names an entry of its `jobs`:
	// the capability is minted as principal job:<name> with that manifest's scope and a ttl clamped to
	// its ttl_secs_max; an undeclared job mints nothing, and a scope that differs from the
	// manifest's is refused. A live job trace re-minted with another job is refused (409).
	TurnBeginRequest struct {
		TraceID       string  `json:"trace_id"`
		ParentTraceID string  `json:"parent_trace_id,omitempty"`
		ParentSpanID  string  `json:"parent_span_id,omitempty"`
		Depth         int     `json:"depth,omitempty"`
		TTLSeconds    float64 `json:"ttl_s,omitempty"`
		Scope         string  `json:"scope,omitempty"`
		Job           string  `json:"job,omitempty"`
		// Task names a standing task the owner wrote: the capability is minted as principal task:<name>, and only if the console wrote that
		// task's terms to /policy/task-terms.json (a task with none, or whose terms name a hard line, mints nothing). The task's words are its
		// terms' instructions, so a mint naming a task carries no owner_text, session or urls of its own.
		Task string `json:"task,omitempty"`
		// Park names an open parked call (the id the sentinel made, `park-<hex>`): the capability is minted to run that one call, once, with no
		// model, as principal task:<name> confined to the call's fingerprint (Kind "perform"), for two minutes. The trace, the task and the
		// fingerprint come from the park's own file, never from the body, so a mint naming a park carries no trace, task, job, scope, lineage,
		// session or urls of its own. It is refused (409) while the trace holds a live capability, when the park was spent, and when the task's
		// terms are gone.
		Park string `json:"park,omitempty"`

		// URLs are the owner's own message's, issued as handles; a mint naming a parent carries none (400).
		URLs []string `json:"urls,omitempty"`

		// SessionID is the chat session this turn runs in. The ledger keeps the session's posture
		// beside the trace's, with no TTL, until /grants/release names `session:<id>` (Start clean).
		SessionID string `json:"session_id,omitempty"`

		// OwnerText is what the owner typed to start this turn, never the model's words or a tool's
		// result. The sentinel keeps it per session as the words an outbound string must come from
		// once the session has read the internet; a mint naming a parent carries none (400).
		OwnerText string `json:"owner_text,omitempty"`

		// Mode is the chat's permission mode for this turn (`manual`, `accept_edits`, `plan`, `auto`), stated by the console from the
		// owner's own request and never from a row the agent can write; PlanApproved says the turn carries a plan the owner approved, which
		// makes Plan read as Accept edits. Empty keeps the trace's binding, else the chat's last stated mode, else Manual (policy/modes.go).
		// Any other word is a 400. Only this door binds a mode: the agent and the rooms never hold the bearer it needs.
		Mode         string `json:"mode,omitempty"`
		PlanApproved bool   `json:"plan_approved,omitempty"`
	}

	// TurnBeginResponse hands back the capability a turn's own calls present as their
	// bearer. Capability is empty only on a failure Error names; a job or scope the policy
	// refuses, or a parent whose taint could not be copied durably (503), mints nothing.
	TurnBeginResponse struct {
		Version    int    `json:"version"`
		Capability string `json:"capability,omitempty"`
		ExpiresMs  int64  `json:"expires_ms,omitempty"`
		Error      string `json:"error,omitempty"`

		// Posture is what the trace and its session have read as this turn begins: the input to
		// the digest, before any tool call of its own. Absent only on a refusal.
		Posture *Posture `json:"posture,omitempty"`
	}

	// TurnEndRequest is POST /turns/end's body: this trace's own capability stops answering
	// once the deployment's grace has passed. Releases nothing else — a run's grants and a
	// trace's taint keep whatever release path and TTL they have everywhere else in this
	// gateway.
	TurnEndRequest struct {
		TraceID string `json:"trace_id"`
	}

	// TurnEndResponse says whether this trace had a live capability to end (1) or not (0).
	// Zero is an answer, not an error: a trace nothing was ever minted for, or one already
	// ended, has nothing left to end.
	TurnEndResponse struct {
		Version int    `json:"version"`
		Ended   int    `json:"ended"`
		Error   string `json:"error,omitempty"`
	}

	// TurnCheckRequest is POST /turns/check's body: hostd's own introspection, asked fresh
	// on every request it cannot otherwise authenticate — never cached, because a cached
	// yes would outlive the revocation /turns/end exists to make immediate.
	TurnCheckRequest struct {
		Capability string `json:"capability"`
	}

	// TurnCheckResponse says whether Capability is live right now, and for which trace and
	// Principal ("svc:<caller>", "job:<name>"). Those and ExpiresMs are empty whenever OK is false.
	TurnCheckResponse struct {
		Version   int    `json:"version"`
		OK        bool   `json:"ok"`
		TraceID   string `json:"trace_id,omitempty"`
		Principal string `json:"principal,omitempty"`
		ExpiresMs int64  `json:"expires_ms,omitempty"`
		// RootTraceID is the original task this capability descends from: a subagent's capability names the run that started it, so hostd counts a
		// run's children against one limit.
		RootTraceID string `json:"root_trace_id,omitempty"`
		// BudgetUSD is the most this run may spend on a metered model, present only for a capability minted as task:<name>, from that task's terms
		// (0 is a task that stays on this machine). A task whose terms cannot be read now answers 0, never "no limit".
		BudgetUSD *float64 `json:"budget_usd,omitempty"`
	}

	// TurnSayRequest is POST /turns/say's body: what the owner typed while this trace's turn was running, said by the console that took it
	// and by nothing else. It is /turns/begin's owner_text and urls for a message that arrives after the turn began: the session keeps the
	// words (an outbound string may be traced to them once the session has read the internet), and the trace is issued the message's own
	// URLs. It mints nothing and changes no posture. The bearer is the gateway's own, never a turn's capability; the trace must hold a live
	// capability of its own (no parent), and SessionID must be the session it is bound to.
	TurnSayRequest struct {
		TraceID   string   `json:"trace_id"`
		SessionID string   `json:"session_id"`
		OwnerText string   `json:"owner_text"`
		URLs      []string `json:"urls,omitempty"`
	}

	// TurnSayResponse says the words were kept. Error is set for every refusal.
	TurnSayResponse struct {
		Version int    `json:"version"`
		Said    bool   `json:"said"`
		Error   string `json:"error,omitempty"`
	}

	// TurnAnswerRequest is POST /turns/answer's body: after a plugin call returns, the turn posts what it answered, under its own
	// capability (the session is the one its trace is bound to, and no field names one). Two posts share the route. THE STRINGS:
	// Plugin, Strings and Numbers (the answer's JSON number literals as written, which the sentinel spells as a call does), so the sentinel can tell a string the called plugin returned from one another plugin's answer chose. THE
	// TEXT: Source, Span and Text, a read's words, so the sentinel can keep keyed fingerprints of what this session read and tell
	// when a run of them goes out in a search or a URL (docs/specs/read-leak.md). Source is plugin (Plugin names it), memory,
	// shell or web (a page or a search's results, kept for a future prompt's call alone); Span is the call's own span, which all chunks of one read share; an empty Text answers the span of a call that failed
	// and keeps nothing. Both are bounded (internal/policy MaxAnswerStrings, MaxAnswerBytes, MaxReadChunkBytes) and refused whole when over.
	// The text is hashed and dropped: it is never logged, audited, traced or returned.
	TurnAnswerRequest struct {
		Plugin  string   `json:"plugin,omitempty"`
		Strings []string `json:"strings,omitempty"`
		Numbers []string `json:"numbers,omitempty"`
		Source  string   `json:"source,omitempty"`
		Span    string   `json:"span,omitempty"`
		Text    string   `json:"text,omitempty"`
	}

	// TurnAnswerResponse says how many distinct strings the sentinel kept, and how many prints a text post added. Error is set for every refusal.
	TurnAnswerResponse struct {
		Version int    `json:"version"`
		Kept    int    `json:"kept"`
		Prints  int    `json:"prints"`
		Error   string `json:"error,omitempty"`
	}

	// ThreadSpan is one row or block of a conversation as a turn is about to replay it, with the origin the console stored for it. Role is the
	// row's own; Kind, Source and Receipt are the origin (all empty for a row with none); Trace and Seq are the place the receipt is bound to; SHA256
	// is the digest of the whole text and Text its words, sent for an owner span only (it must hash to SHA256).
	ThreadSpan struct {
		Role    string `json:"role"`
		Trace   string `json:"trace"`
		Seq     int64  `json:"seq"`
		Kind    string `json:"kind,omitempty"`
		Source  string `json:"source,omitempty"`
		Receipt string `json:"receipt,omitempty"`
		SHA256  string `json:"sha256"`
		Text    string `json:"text,omitempty"`
		// Excerpt is the words of a user row or a task's report that has no Text, as the turn will hand them to the model, cut to their first and last 32 KiB when over 64 KiB.
		// It is bound to nothing and trusted for nothing: never compared with SHA256, never the owner's words, never a reason a verdict changes. The sentinel keeps the
		// prints of it for the spans that did not verify as the owner's (and for a task's report), so a spawn's brief, a standing task or a memory write that copies five
		// words of them asks. Over 64 KiB it is ignored, not refused; an old core sends none and nothing breaks.
		Excerpt string `json:"excerpt,omitempty"`
		// Live says the span is a message taken from THIS run's inbox, a table the agent can write: its receipt must then be bound to this turn's own trace, so a
		// genuine message of an earlier run, copied in, verifies for nothing.
		Live bool `json:"live,omitempty"`
	}

	// TurnThreadRequest is POST /turns/thread's body: the spans a turn is about to replay, presented under the turn's own capability (the session is
	// the one its trace is bound to). The sentinel checks every receipt, feeds the owner-words exemption from the verified owner spans, raises the
	// turn's label for a verified task report and for a user row with no valid receipt, and answers which spans verified.
	TurnThreadRequest struct {
		Spans []ThreadSpan `json:"spans"`
	}

	// TurnThreadResponse says, for each span in order, whether its receipt verified. Enforced is false where the deployment holds no key and so
	// nothing is checked. Error is set for every refusal; a presentation whose taint could not be written is refused whole (503) and the caller
	// must treat every span as unverified. Outside says the presentation raised the turn's label: a user row or a report nothing vouches for, or the
	// report of a task that read anything; a report of a task that read nothing raises nothing.
	TurnThreadResponse struct {
		Version  int    `json:"version"`
		Enforced bool   `json:"enforced"`
		Verified []bool `json:"verified,omitempty"`
		Outside  bool   `json:"outside"`
		Error    string `json:"error,omitempty"`
	}

	// ProvenanceMintRequest is POST /provenance/mint's body, behind the gateway's own bearer (the console's): mint the receipt for a span the console
	// is writing. Kind is owner or child (`system` is a kind the sentinel verifies and nothing yet writes); no other kind carries a receipt. The text is bound by its digest and never sent: the sentinel needs the
	// hash to sign and the words of nothing it does not already hold.
	ProvenanceMintRequest struct {
		SessionID string `json:"session_id"`
		TraceID   string `json:"trace_id"`
		Seq       int64  `json:"seq"`
		Kind      string `json:"kind"`
		Source    string `json:"source"`
		SHA256    string `json:"sha256"`
	}

	// ProvenanceMintResponse hands back the receipt, or none where the deployment holds no key (Enforced false).
	ProvenanceMintResponse struct {
		Version  int    `json:"version"`
		Enforced bool   `json:"enforced"`
		Receipt  string `json:"receipt,omitempty"`
		Error    string `json:"error,omitempty"`
	}

	// ProvenanceBackfillRequest is POST /provenance/backfill's body, behind the gateway's own bearer (the console's): the one-time vouching for the owner rows that predate receipts.
	// The console asks at every start and the sentinel refuses once it has closed its own latch, which a last batch (`done`) or the first turn begun closes: the "once" is the
	// sentinel's, never a flag in a table the agent can write. Each row is owner words with source `legacy`. At most 512 rows.
	ProvenanceBackfillRequest struct {
		Rows []BackfillRow `json:"rows"`
		Done bool          `json:"done,omitempty"`
	}

	// BackfillRow is one old row: where it sits and the digest of its words.
	BackfillRow struct {
		SessionID string `json:"session_id"`
		Seq       int64  `json:"seq"`
		SHA256    string `json:"sha256"`
	}

	// ProvenanceBackfillResponse hands back one receipt per row, in order (empty where the deployment holds no key, Enforced false). Closed says the latch is shut (409): nothing is
	// vouched for, now or at any later start.
	ProvenanceBackfillResponse struct {
		Version  int      `json:"version"`
		Enforced bool     `json:"enforced"`
		Closed   bool     `json:"closed,omitempty"`
		Receipts []string `json:"receipts,omitempty"`
		Error    string   `json:"error,omitempty"`
	}

	// TurnSummaryRequest is POST /turns/summary's body, behind the turn's own capability: the run has just written a compaction summary and asks for the sentinel's word that what it
	// folded held nothing from outside. Only the digest of the summary's text and the place it will sit; the sentinel names the session and the trace from the capability.
	TurnSummaryRequest struct {
		Seq    int64  `json:"seq"`
		SHA256 string `json:"sha256"`
	}

	// TurnSummaryResponse hands back a `system` receipt with the source `summary`, or none (a 200 with no receipt) when the run's label is not clean: a summary nothing vouches for is
	// outside text on its replay.
	TurnSummaryResponse struct {
		Version  int    `json:"version"`
		Enforced bool   `json:"enforced"`
		Receipt  string `json:"receipt,omitempty"`
		Error    string `json:"error,omitempty"`
	}

	// TurnRecalledRequest is POST /turns/recalled's body, behind the turn's own capability, before the model runs: the memory search found
	// Notes lines for the turn, which the model is handed beside the question. The sentinel names the chat from the capability. Text is those
	// lines, cut at policy.MaxRecallTextBytes: their words are hashed and kept, so a task whose brief carries none holds no recall. Outside is
	// true when any line is labelled [outside] or [tainted-derived]: a brief written after it may have been steered, and its tasks hold the recall.
	TurnRecalledRequest struct {
		Notes   int    `json:"notes"`
		Text    string `json:"text,omitempty"`
		Outside bool   `json:"outside,omitempty"`
	}

	// TurnRecalledResponse says whether the chat now holds the private posture (false for a trace bound to no chat).
	TurnRecalledResponse struct {
		Version int    `json:"version"`
		Held    bool   `json:"held"`
		Error   string `json:"error,omitempty"`
	}

	// ProvenanceSummaryRequest is POST /provenance/summary's body, behind the gateway's own bearer (the console's): the console has just written the compaction summary of a manual /compact,
	// which no run wrote and so no run ledger can speak for. TraceID is the compaction's own run id; SHA256 is the digest of the summary's text; Spans is what the summary folded that claims an
	// origin (a user row, anything with a receipt), at most 4096. The sentinel signs only when every one of them verifies in the session, none is a task's report, and the conversation's own
	// posture says nothing has been read from outside since the owner last started it clean.
	ProvenanceSummaryRequest struct {
		SessionID string       `json:"session_id"`
		TraceID   string       `json:"trace_id"`
		SHA256    string       `json:"sha256"`
		Spans     []ThreadSpan `json:"spans"`
	}

	// ProvenanceSummaryResponse hands back a `system` receipt with the source `summary` bound to the session, the trace, place 0 and the digest, or none (a 200 with no receipt, and Why in plain
	// words) when the range or the conversation is not known clean: a summary nothing vouches for is outside text on its replay. Enforced is false where the deployment holds no key.
	ProvenanceSummaryResponse struct {
		Version  int    `json:"version"`
		Enforced bool   `json:"enforced"`
		Receipt  string `json:"receipt,omitempty"`
		Why      string `json:"why,omitempty"`
		Error    string `json:"error,omitempty"`
	}

	// ProvenanceVerifyRequest is POST /provenance/verify's body, behind the gateway's own bearer: the console asks whether the receipts of rows it is
	// about to show verify in a session. It changes nothing.
	ProvenanceVerifyRequest struct {
		SessionID string       `json:"session_id"`
		Spans     []ThreadSpan `json:"spans"`
	}

	// ProvenanceVerifyResponse says, for each span in order, whether its receipt verified.
	ProvenanceVerifyResponse struct {
		Version  int    `json:"version"`
		Enforced bool   `json:"enforced"`
		Verified []bool `json:"verified,omitempty"`
		Error    string `json:"error,omitempty"`
	}

	// TurnChildRequest is POST /turns/child's body: mint a capability for a subagent's own
	// trace. The bearer is the parent's own live capability, never the gateway's token: a
	// caller names no parent trace here because the capability it presents already is one.
	// ParentSpanID is the spawning call's own span, required: the lineage piece the
	// parent's capability does not carry, and what tells a sibling's span from this one's.
	// The named trace must be unknown (`Store.Known`/`policy.HasRunState`), or 409. Scope, when
	// set, names an entry of policy.json's `scopes` the child is limited to: it may only narrow, so
	// a scoped parent's child must be within the parent's scope (else 403 scope-wider-than-parent,
	// nothing minted), an unscoped parent's child may state any defined scope, and one the policy
	// does not define is 400. Left out, the child copies its parent's scope.
	TurnChildRequest struct {
		TraceID      string `json:"trace_id"`
		ParentSpanID string `json:"parent_span_id"`
		Scope        string `json:"scope,omitempty"`

		// URLs is always refused (400): only the owner's message issues them; a child inherits its parent's.
		URLs []string `json:"urls,omitempty"`
	}

	// TurnChildResponse hands back the child's own capability, which is not ended with the parent's.
	// Error is set for a dead bearer, an already-known trace, an empty ParentSpanID, or a
	// tainted parent whose taint could not be copied to the child durably.
	TurnChildResponse struct {
		Version    int    `json:"version"`
		Capability string `json:"capability,omitempty"`
		ExpiresMs  int64  `json:"expires_ms,omitempty"`
		Error      string `json:"error,omitempty"`
	}
)
