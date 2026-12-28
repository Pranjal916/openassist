package v1

// The approvals page's two gateway routes: GET /grants lists the run and task grants this
// gateway holds, and POST /grants/revoke drops one by id. Both take the standing bearer, like
// /grants/release, and neither writes a grant.
type (
	// Grant is one standing "Allow for this task": `what` is the tool and target the card
	// showed, `scope` is "run" (this conversation's run), "chat" (a private mark allowed for a chat: until Start clean, at most seven
	// days) or "task" (a background task, released when it settles), and the times are unix milliseconds. `approval_id` is the console's id for the
	// approval that was tapped, which is how the page names who gave the grant; `last_used` is
	// the time of the latest call the grant covered, absent while it has covered none.
	Grant struct {
		ID         string `json:"id"`
		What       string `json:"what"`
		Tool       string `json:"tool"`
		Target     string `json:"target,omitempty"`
		Scope      string `json:"scope"`
		GrantedAt  int64  `json:"granted_at"`
		Until      int64  `json:"until"`
		ApprovalID string `json:"approval_id,omitempty"`
		LastUsed   int64  `json:"last_used,omitempty"`
	}

	// GrantsResponse is what GET /grants answers: every grant still in force, oldest first.
	GrantsResponse struct {
		Version int     `json:"version"`
		Grants  []Grant `json:"grants"`
		Error   string  `json:"error,omitempty"`
	}

	// RevokeRequest names the one grant to drop, by the id GET /grants listed.
	RevokeRequest struct {
		ID string `json:"id"`
	}

	// RevokeResponse says the grant was dropped; an unknown or expired id is a 404 with
	// `revoked` false and an `error`.
	RevokeResponse struct {
		Version int    `json:"version"`
		Revoked bool   `json:"revoked"`
		Error   string `json:"error,omitempty"`
	}
)
