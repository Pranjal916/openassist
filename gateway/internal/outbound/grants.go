package outbound

import (
	"encoding/json"
	"fmt"
	"net/http"
	"sync"

	"openassist/gateway/internal/ticket"
)

// Grants is the sentinel's half of the edge wire: it mints the one-shot ticket a fetch or search
// is performed under, and answers the edge's two questions about it.
//
// THE DECISION IS A PRECONDITION OF THE DIAL. The edge presents the ticket and the exact call it
// is about to make before it opens a connection; a missing, spent, expired or mismatched ticket is
// refused here, and the edge does not dial. For a fetch the ticket then stays an open session
// until the sentinel's call returns, so the edge can ask again for each redirect target and get
// the same rule chain's answer. A redirect question for a ticket that was never redeemed, or for
// a fetch that has finished, is refused. A search holds no redirect session: the broker's same-host
// rule for it runs inside the edge.
type Grants struct {
	tickets *ticket.Tickets
	maxBody int64

	mu       sync.Mutex
	sessions map[string]*session
}

type session struct {
	redeemed bool
	decide   func(string) error // nil for a search: its redirect rule lives in the edge
}

// NewGrants returns an empty store. requestBytes bounds a request body the routes read.
func NewGrants(requestBytes int) *Grants {
	return &Grants{tickets: ticket.NewTickets(), maxBody: int64(requestBytes),
		sessions: map[string]*session{}}
}

// open mints a ticket for binding and registers its redirect closure. The returned func ends the
// session; the caller defers it.
func (g *Grants) open(binding string, decide func(string) error) (string, func(), error) {
	id, err := g.tickets.Mint(binding)
	if err != nil {
		return "", nil, err
	}
	g.mu.Lock()
	g.sessions[id] = &session{decide: decide}
	g.mu.Unlock()
	return id, func() {
		g.mu.Lock()
		delete(g.sessions, id)
		g.mu.Unlock()
	}, nil
}

// Handler serves PathRedeem and PathRedirect. WHO MAY CALL is the caller's gate, not this
// handler's: the sentinel mounts it behind a check that the hop table named the edge.
func (g *Grants) Handler() http.Handler {
	mux := http.NewServeMux()
	mux.HandleFunc(PathRedeem, g.redeem)
	mux.HandleFunc(PathRedirect, g.redirect)
	return mux
}

func answer(w http.ResponseWriter, status int, v Verdict) {
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(status)
	_ = json.NewEncoder(w).Encode(v)
}

func (g *Grants) redeem(w http.ResponseWriter, r *http.Request) {
	if r.Method != http.MethodPost {
		answer(w, http.StatusMethodNotAllowed, Verdict{Reason: "POST required"})
		return
	}
	r.Body = http.MaxBytesReader(w, r.Body, g.maxBody)
	var in RedeemWire
	if err := json.NewDecoder(r.Body).Decode(&in); err != nil {
		answer(w, http.StatusBadRequest, Verdict{Reason: fmt.Sprintf("unreadable request: %v", err)})
		return
	}
	var binding string
	switch in.Op {
	case OpFetch:
		binding = FetchBinding(in.Method, in.URL)
	case OpSource:
		binding = SourceBinding(in.Method, in.URL)
	case OpSearch:
		binding = SearchBinding(in.Base, in.Query)
	default:
		answer(w, http.StatusBadRequest, Verdict{Reason: "unknown operation"})
		return
	}
	if err := g.tickets.Redeem(in.Ticket, binding); err != nil {
		answer(w, http.StatusForbidden, Verdict{Reason: err.Error()})
		return
	}
	g.mu.Lock()
	if s := g.sessions[in.Ticket]; s != nil {
		s.redeemed = true
	}
	g.mu.Unlock()
	answer(w, http.StatusOK, Verdict{OK: true})
}

func (g *Grants) redirect(w http.ResponseWriter, r *http.Request) {
	if r.Method != http.MethodPost {
		answer(w, http.StatusMethodNotAllowed, Verdict{Reason: "POST required"})
		return
	}
	r.Body = http.MaxBytesReader(w, r.Body, g.maxBody)
	var in RedirectWire
	if err := json.NewDecoder(r.Body).Decode(&in); err != nil {
		answer(w, http.StatusBadRequest, Verdict{Reason: fmt.Sprintf("unreadable request: %v", err)})
		return
	}
	g.mu.Lock()
	s := g.sessions[in.Ticket]
	var decide func(string) error
	ok := s != nil && s.redeemed
	if ok {
		decide = s.decide
	}
	g.mu.Unlock()
	if !ok || decide == nil {
		answer(w, http.StatusForbidden, Verdict{Reason: "no open fetch holds this ticket"})
		return
	}
	if err := decide(in.URL); err != nil {
		answer(w, http.StatusForbidden, Verdict{Reason: err.Error()})
		return
	}
	answer(w, http.StatusOK, Verdict{OK: true})
}
