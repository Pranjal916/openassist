package server

import (
	"encoding/json"
	"errors"
	"fmt"
	"net/http"

	v1 "openassist/gateway/api/v1"
	"openassist/gateway/internal/capability"
	"openassist/gateway/internal/policy"
)

// maxThreadBodyBytes caps what the presentation doors read: policy.MaxThreadSpans spans, each a pair of 64-hex strings and an owner's words
// (4096 runes, six bytes a byte when every one is escaped).
const maxThreadBodyBytes = 2 << 20

// validDigest reports whether `s` is the lowercase hex of a SHA-256, the only form a receipt binds a text by.
func validDigest(s string) bool {
	if len(s) != 64 {
		return false
	}
	for _, c := range s {
		if (c < '0' || c > '9') && (c < 'a' || c > 'f') {
			return false
		}
	}
	return true
}

func threadSpans(in []v1.ThreadSpan) []policy.ThreadSpan {
	out := make([]policy.ThreadSpan, len(in))
	for i, s := range in {
		out[i] = policy.ThreadSpan{Role: s.Role, Trace: s.Trace, Seq: s.Seq, Kind: s.Kind, Source: s.Source, Receipt: s.Receipt, SHA256: s.SHA256, Text: s.Text, Excerpt: s.Excerpt, Live: s.Live}
	}
	return out
}

// handleProvenanceMint mints the receipt for a span the console is writing: the owner's message, a task's report. It is the console's act alone,
// behind the gateway's own bearer (the `services` block grants /provenance/ to the console and nobody else), so the agent, which holds a turn's
// capability and can write any row of its own database, cannot mint one. Only a kind that carries a receipt is minted for (provenance.Signed);
// with no key it answers `enforced: false` and no receipt, which the console reads as "nothing to check here". It writes nothing and is not audited.
func (s *gatewayServer) handleProvenanceMint(w http.ResponseWriter, r *http.Request) {
	refuse := func(status int, why string) {
		writeJSON(w, status, v1.ProvenanceMintResponse{Version: v1.Version, Error: why})
	}
	if r.Method != http.MethodPost {
		refuse(http.StatusMethodNotAllowed, "POST required")
		return
	}
	if !s.bearerOK(r) {
		refuse(http.StatusUnauthorized, "Authorization: Bearer <the instance's api token> required")
		return
	}
	r.Body = http.MaxBytesReader(w, r.Body, maxBodyBytes)
	var req v1.ProvenanceMintRequest
	dec := json.NewDecoder(r.Body)
	dec.DisallowUnknownFields()
	if err := dec.Decode(&req); err != nil {
		refuse(http.StatusBadRequest, fmt.Sprintf("the body could not be read: %v", err))
		return
	}
	// `system` is verified (policy.SignedKind) and not minted: nothing writes one yet, so the door that signs for any digest does not offer it.
	if req.Kind != "owner" && req.Kind != "child" {
		refuse(http.StatusBadRequest, "the console mints owner and child receipts; every other origin is outside text and carries none")
		return
	}
	if req.SessionID == "" || req.TraceID == "" {
		refuse(http.StatusBadRequest, "session_id and trace_id are required: a receipt is bound to the place it sits")
		return
	}
	if !validDigest(req.SHA256) {
		refuse(http.StatusBadRequest, "sha256 is the 64 lowercase hex digits of the text's SHA-256")
		return
	}
	receipt := policy.MintReceipt(req.SessionID, req.TraceID, req.Seq, req.Kind, req.Source, req.SHA256)
	writeJSON(w, http.StatusOK, v1.ProvenanceMintResponse{Version: v1.Version, Enforced: receipt != "", Receipt: receipt})
}

// maxBackfillRows is how many old rows one backfill call vouches for.
const maxBackfillRows = 512

// backfillTrace is the place an old row is bound to: it ran under no trace the console kept.
const backfillTrace = "legacy"

// handleProvenanceBackfill is the one-time vouching for the owner rows that predate receipts. The console asks at EVERY start, for the rows that have none, and the "once" is the
// sentinel's own: the latch (policy.BackfillOpen) shuts for good with the console's last batch (`done`) or at the first turn begun, so nothing the console reads from the agent's
// database (a `schema_version` row, a count, a column) can reopen the door, and a forged row that sits among the NULL origins at a later start is refused with the rest. The receipt is
// owner words with the source `legacy` and the place the row sits. It is the console's alone, behind its bearer, and never offered to a turn.
func (s *gatewayServer) handleProvenanceBackfill(w http.ResponseWriter, r *http.Request) {
	refuse := func(status int, why string) {
		writeJSON(w, status, v1.ProvenanceBackfillResponse{Version: v1.Version, Error: why})
	}
	if r.Method != http.MethodPost {
		refuse(http.StatusMethodNotAllowed, "POST required")
		return
	}
	if !s.bearerOK(r) {
		refuse(http.StatusUnauthorized, "Authorization: Bearer <the instance's api token> required")
		return
	}
	r.Body = http.MaxBytesReader(w, r.Body, maxThreadBodyBytes)
	var req v1.ProvenanceBackfillRequest
	dec := json.NewDecoder(r.Body)
	dec.DisallowUnknownFields()
	if err := dec.Decode(&req); err != nil {
		refuse(http.StatusBadRequest, fmt.Sprintf("the body could not be read: %v", err))
		return
	}
	// With no key nothing is minted, nothing is enforced and nothing is latched: a key added later finds the door open for the one start that follows.
	if _, enforced := policy.VerifyReceipt("", policy.ThreadSpan{}); !enforced {
		writeJSON(w, http.StatusOK, v1.ProvenanceBackfillResponse{Version: v1.Version})
		return
	}
	if !policy.BackfillOpen() {
		writeJSON(w, http.StatusConflict, v1.ProvenanceBackfillResponse{Version: v1.Version, Enforced: true, Closed: true,
			Error: "the one-time vouching for old rows is over: a row with no receipt is outside text"})
		return
	}
	if len(req.Rows) > maxBackfillRows {
		refuse(http.StatusRequestEntityTooLarge, fmt.Sprintf("a backfill carries at most %d rows", maxBackfillRows))
		return
	}
	receipts := make([]string, len(req.Rows))
	for i, row := range req.Rows {
		if row.SessionID == "" || !validDigest(row.SHA256) {
			refuse(http.StatusBadRequest, "each row needs a session_id and the 64 lowercase hex digits of its words' SHA-256")
			return
		}
		receipts[i] = policy.MintReceipt(row.SessionID, backfillTrace, row.Seq, "owner", policy.LegacySource, row.SHA256)
	}
	// SHUT BEFORE ANYTHING IS HANDED OVER: a latch that could not be written means no receipt leaves, because the next start would find the door open.
	if req.Done {
		if err := policy.CloseBackfill(); err != nil {
			refuse(http.StatusServiceUnavailable, "the latch could not be written, so nothing is vouched for")
			return
		}
	}
	writeJSON(w, http.StatusOK, v1.ProvenanceBackfillResponse{Version: v1.Version, Enforced: true, Receipts: receipts})
}

// handleTurnsSummary is a clean run's word on the compaction summary it has just written (policy.MintSummaryReceipt): a `system` receipt over the digest of the summary's text, in the
// session and the trace the turn's own capability names, when the sentinel saw the run begin and its own ledger has never had anything recorded against it (a restart does not clear that). The summary is the model's words about a conversation,
// signed by nobody else: a replay that finds no receipt reads it as outside text, so a run that was not clean gets none and the next turn is told. Only a turn's capability asks (the
// standing bearer owns no run); it writes nothing.
func (s *gatewayServer) handleTurnsSummary(w http.ResponseWriter, r *http.Request) {
	refuse := func(status int, why string, enforced bool) {
		writeJSON(w, status, v1.TurnSummaryResponse{Version: v1.Version, Enforced: enforced, Error: why})
	}
	if r.Method != http.MethodPost {
		refuse(http.StatusMethodNotAllowed, "POST required", false)
		return
	}
	trace, _, _, _, viaCapability, ok, _ := s.bearerOrCapability(r)
	if !ok {
		refuse(http.StatusUnauthorized, "Authorization: Bearer <the turn's capability> required", false)
		return
	}
	if !viaCapability {
		refuse(http.StatusForbidden, "a summary is vouched for under the turn's own capability; the standing bearer owns no run", false)
		return
	}
	if g, _ := s.capabilities.Grant(bearerToken(r), s.turnGrace); g.Kind == capability.KindPerform {
		refuse(http.StatusForbidden, "a capability that runs one parked call writes no summary", false)
		return
	}
	r.Body = http.MaxBytesReader(w, r.Body, maxBodyBytes)
	var req v1.TurnSummaryRequest
	dec := json.NewDecoder(r.Body)
	dec.DisallowUnknownFields()
	if err := dec.Decode(&req); err != nil {
		refuse(http.StatusBadRequest, fmt.Sprintf("the body could not be read: %v", err), true)
		return
	}
	if !validDigest(req.SHA256) {
		refuse(http.StatusBadRequest, "sha256 is the 64 lowercase hex digits of the summary's SHA-256", true)
		return
	}
	receipt, enforced := policy.MintSummaryReceipt(trace, req.Seq, req.SHA256)
	writeJSON(w, http.StatusOK, v1.TurnSummaryResponse{Version: v1.Version, Enforced: enforced, Receipt: receipt})
}

// handleProvenanceSummary is the console's door for the summary of a manual /compact (policy.MintFoldedSummaryReceipt): no run wrote it, so the run's ledger cannot speak for it, and the console presents
// what the summary folded instead. The standing bearer and nothing else, like the mint beside it (a turn's capability asks `/turns/summary`, which a run's own ledger answers). It writes nothing
// and is not audited. A summary it will not sign for is a 200 with no receipt and the reason, which the console reads as outside text.
func (s *gatewayServer) handleProvenanceSummary(w http.ResponseWriter, r *http.Request) {
	refuse := func(status int, why string) {
		writeJSON(w, status, v1.ProvenanceSummaryResponse{Version: v1.Version, Error: why})
	}
	if r.Method != http.MethodPost {
		refuse(http.StatusMethodNotAllowed, "POST required")
		return
	}
	if !s.bearerOK(r) {
		refuse(http.StatusUnauthorized, "Authorization: Bearer <the instance's api token> required")
		return
	}
	r.Body = http.MaxBytesReader(w, r.Body, maxThreadBodyBytes)
	var req v1.ProvenanceSummaryRequest
	dec := json.NewDecoder(r.Body)
	dec.DisallowUnknownFields()
	if err := dec.Decode(&req); err != nil {
		var tooBig *http.MaxBytesError
		if errors.As(err, &tooBig) {
			refuse(http.StatusRequestEntityTooLarge, fmt.Sprintf("the body is over %d bytes", maxThreadBodyBytes))
			return
		}
		refuse(http.StatusBadRequest, fmt.Sprintf("the body could not be read: %v", err))
		return
	}
	if req.SessionID == "" || req.TraceID == "" {
		refuse(http.StatusBadRequest, "session_id and trace_id are required: a summary is bound to the place it sits")
		return
	}
	if !validDigest(req.SHA256) {
		refuse(http.StatusBadRequest, "sha256 is the 64 lowercase hex digits of the summary's SHA-256")
		return
	}
	if len(req.Spans) > policy.MaxFoldedSpans {
		refuse(http.StatusRequestEntityTooLarge, fmt.Sprintf("a summary's range carries at most %d spans", policy.MaxFoldedSpans))
		return
	}
	receipt, enforced, why := policy.MintFoldedSummaryReceipt(req.SessionID, req.TraceID, req.SHA256, threadSpans(req.Spans))
	writeJSON(w, http.StatusOK, v1.ProvenanceSummaryResponse{Version: v1.Version, Enforced: enforced, Receipt: receipt, Why: why})
}

// handleProvenanceVerify answers, for rows the console is about to show, whether their receipts verify in the session it names. The standing
// bearer and nothing else, like the mint beside it; it changes nothing, so the console may ask as often as it draws a thread.
func (s *gatewayServer) handleProvenanceVerify(w http.ResponseWriter, r *http.Request) {
	refuse := func(status int, why string) {
		writeJSON(w, status, v1.ProvenanceVerifyResponse{Version: v1.Version, Error: why})
	}
	if r.Method != http.MethodPost {
		refuse(http.StatusMethodNotAllowed, "POST required")
		return
	}
	if !s.bearerOK(r) {
		refuse(http.StatusUnauthorized, "Authorization: Bearer <the instance's api token> required")
		return
	}
	r.Body = http.MaxBytesReader(w, r.Body, maxThreadBodyBytes)
	var req v1.ProvenanceVerifyRequest
	dec := json.NewDecoder(r.Body)
	dec.DisallowUnknownFields()
	if err := dec.Decode(&req); err != nil {
		refuse(http.StatusBadRequest, fmt.Sprintf("the body could not be read: %v", err))
		return
	}
	if len(req.Spans) > policy.MaxThreadSpans {
		refuse(http.StatusRequestEntityTooLarge, fmt.Sprintf("a check carries at most %d spans", policy.MaxThreadSpans))
		return
	}
	verified := make([]bool, len(req.Spans))
	enforced := false
	for i, sp := range threadSpans(req.Spans) {
		verified[i], enforced = policy.VerifyReceipt(req.SessionID, sp)
	}
	if len(req.Spans) == 0 {
		_, enforced = policy.VerifyReceipt("", policy.ThreadSpan{})
	}
	writeJSON(w, http.StatusOK, v1.ProvenanceVerifyResponse{Version: v1.Version, Enforced: enforced, Verified: verified})
}

// handleTurnsThread takes the spans a turn is about to replay (policy.PresentThread: P1, P3, P5). The bearer is the turn's own capability, because
// the replay is made in the agent, which holds no standing bearer; the standing bearer owns no session and is refused. The session is the one the
// capability's trace is bound to and the body names none. A presentation whose taint could not be written is refused whole and says so, so the
// caller hands the model every user row as outside data. Nothing is audited: what changes is the trace's taint, which every later decision reads.
func (s *gatewayServer) handleTurnsThread(w http.ResponseWriter, r *http.Request) {
	refuse := func(status int, why string, enforced bool) {
		writeJSON(w, status, v1.TurnThreadResponse{Version: v1.Version, Enforced: enforced, Error: why})
	}
	if r.Method != http.MethodPost {
		refuse(http.StatusMethodNotAllowed, "POST required", false)
		return
	}
	trace, _, _, _, viaCapability, ok, _ := s.bearerOrCapability(r)
	if !ok {
		refuse(http.StatusUnauthorized, "Authorization: Bearer <the turn's capability> required", false)
		return
	}
	if !viaCapability {
		refuse(http.StatusForbidden, "a thread is presented under the turn's own capability; the standing bearer owns no session", false)
		return
	}
	if g, _ := s.capabilities.Grant(bearerToken(r), s.turnGrace); g.Kind == capability.KindPerform {
		refuse(http.StatusForbidden, "a capability that runs one parked call replays no thread: no model reads it", false)
		return
	}
	r.Body = http.MaxBytesReader(w, r.Body, maxThreadBodyBytes)
	var req v1.TurnThreadRequest
	dec := json.NewDecoder(r.Body)
	dec.DisallowUnknownFields()
	if err := dec.Decode(&req); err != nil {
		var tooBig *http.MaxBytesError
		if errors.As(err, &tooBig) {
			refuse(http.StatusRequestEntityTooLarge, fmt.Sprintf("the body is over %d bytes", maxThreadBodyBytes), true)
			return
		}
		refuse(http.StatusBadRequest, fmt.Sprintf("the body could not be read as {\"spans\": [...]}: %v", err), true)
		return
	}
	verified, outside, enforced, err := policy.PresentThreadReads(trace, threadSpans(req.Spans), s.currentPolicy().ReadWords())
	switch {
	case errors.Is(err, policy.ErrThreadTooBig):
		refuse(http.StatusRequestEntityTooLarge, err.Error(), enforced)
	case errors.Is(err, policy.ErrThreadUnwritable):
		refuse(http.StatusServiceUnavailable, err.Error(), enforced)
	case err != nil:
		refuse(http.StatusConflict, err.Error(), enforced)
	default:
		writeJSON(w, http.StatusOK, v1.TurnThreadResponse{Version: v1.Version, Enforced: enforced, Verified: verified, Outside: outside})
	}
}
