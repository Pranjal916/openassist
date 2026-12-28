package outbound

import (
	"bytes"
	"encoding/json"
	"errors"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
)

func post2(t *testing.T, h http.Handler, path string, v any) (int, Verdict) {
	t.Helper()
	body, _ := json.Marshal(v)
	rec := httptest.NewRecorder()
	h.ServeHTTP(rec, httptest.NewRequest(http.MethodPost, path, bytes.NewReader(body)))
	var out Verdict
	_ = json.Unmarshal(rec.Body.Bytes(), &out)
	return rec.Code, out
}

// A redirect question is answered only for a ticket that was redeemed and whose fetch is still
// open. The control on each refusal is the same ticket answered once it is in that state.
func TestARedirectIsAnsweredOnlyForARedeemedOpenFetch(t *testing.T) {
	g := NewGrants(4096)
	h := g.Handler()
	var asked []string
	id, done, err := g.open(FetchBinding("GET", "https://a.example/"), func(u string) error {
		asked = append(asked, u)
		if strings.Contains(u, "no.example") {
			return errors.New("not allowed")
		}
		return nil
	})
	if err != nil {
		t.Fatal(err)
	}

	if code, _ := post2(t, h, PathRedirect, RedirectWire{Ticket: id, URL: "https://b.example/"}); code != http.StatusForbidden {
		t.Fatalf("a redirect asked before the ticket was redeemed: HTTP %d, want 403", code)
	}
	if len(asked) != 0 {
		t.Fatalf("the rule chain was asked %v before redemption", asked)
	}
	if code, v := post2(t, h, PathRedeem, RedeemWire{Ticket: id, Op: OpFetch, Method: "GET",
		URL: "https://a.example/"}); code != http.StatusOK || !v.OK {
		t.Fatalf("redeeming the matching call: HTTP %d %+v", code, v)
	}
	if code, v := post2(t, h, PathRedirect, RedirectWire{Ticket: id, URL: "https://b.example/"}); code != http.StatusOK || !v.OK {
		t.Fatalf("control, a redirect after redemption: HTTP %d %+v", code, v)
	}
	if code, v := post2(t, h, PathRedirect, RedirectWire{Ticket: id, URL: "https://no.example/"}); code != http.StatusForbidden ||
		!strings.Contains(v.Reason, "not allowed") {
		t.Fatalf("a redirect the chain refuses: HTTP %d %+v, want 403 with its reason", code, v)
	}
	done()
	if code, _ := post2(t, h, PathRedirect, RedirectWire{Ticket: id, URL: "https://b.example/"}); code != http.StatusForbidden {
		t.Fatalf("a redirect after the fetch ended: HTTP %d, want 403", code)
	}
}

// A search ticket is not a fetch ticket, and a fetch ticket cannot be spent as a search.
func TestATicketIsSpentOnlyForItsOwnKindOfCall(t *testing.T) {
	g := NewGrants(4096)
	h := g.Handler()
	id, done, _ := g.open(SearchBinding("https://s.example", "q"), nil)
	defer done()
	if code, _ := post2(t, h, PathRedeem, RedeemWire{Ticket: id, Op: OpFetch, Method: "GET",
		URL: "https://s.example"}); code != http.StatusForbidden {
		t.Fatalf("a search ticket spent as a fetch: HTTP %d, want 403", code)
	}
	// Spending it wrongly burned it (an oracle gets one question), so the control mints again.
	id2, done2, _ := g.open(SearchBinding("https://s.example", "q"), nil)
	defer done2()
	if code, _ := post2(t, h, PathRedeem, RedeemWire{Ticket: id2, Op: OpSearch,
		Base: "https://s.example", Query: "q"}); code != http.StatusOK {
		t.Fatalf("control, the search ticket spent as a search: HTTP %d, want 200", code)
	}
}

// The method is part of what a ticket is for: a GET ticket presented as a HEAD is refused (and
// burned), where the matching method redeems.
func TestAGetTicketPresentedAsAHeadIsRefused(t *testing.T) {
	g := NewGrants(4096)
	h := g.Handler()
	id, done, _ := g.open(FetchBinding("GET", "https://a.example/"), func(string) error { return nil })
	defer done()
	if code, _ := post2(t, h, PathRedeem, RedeemWire{Ticket: id, Op: OpFetch, Method: "HEAD",
		URL: "https://a.example/"}); code != http.StatusForbidden {
		t.Fatalf("a GET ticket presented as HEAD: HTTP %d, want 403", code)
	}
	id2, done2, _ := g.open(FetchBinding("GET", "https://a.example/"), func(string) error { return nil })
	defer done2()
	if code, _ := post2(t, h, PathRedeem, RedeemWire{Ticket: id2, Op: OpFetch, Method: "GET",
		URL: "https://a.example/"}); code != http.StatusOK {
		t.Fatalf("control, the matching method: HTTP %d, want 200", code)
	}
}
