package broker

import (
	"context"
	"errors"
	"fmt"
	"html"
	"net"
	"net/url"
	"regexp"
	"strings"
	"time"

	"openassist/gateway/internal/egress"
)

// SearchRequest is one web search this gateway will make, fully decided.
//
// THE CALLER NAMES A QUERY AND NEVER A URL. `Base` is the destination the rule chain decided
// — the operator's `tool_hosts.web_search`, never an argument — and this file builds the
// request from it, so there is no argument a model could fill that chooses where the query
// goes or what else rides with it.
type SearchRequest struct {
	Base    string
	Query   string
	Timeout time.Duration
	Limits  Limits

	// forbid is Fetch's own unexported switch, passed through for the same reason and
	// reachable from the same place: this package's tests.
	forbid func(net.IP) error
}

// ResultShape bounds what a search returns: how many results, and the characters kept of a title and of a
// snippet. They only shape output (the body cap already bounds the input); the edge's settings
// supply them and none has a default here.
type ResultShape struct {
	Results, Title, Snippet int
}

func (r ResultShape) check() error {
	for _, f := range []struct {
		name string
		n    int
	}{{"results", r.Results}, {"title characters", r.Title}, {"snippet characters", r.Snippet}} {
		if f.n <= 0 {
			return fmt.Errorf("the search result shape has no %s limit set", f.name)
		}
	}
	return nil
}

// SearchResult is what the search engine said, already read.
type SearchResult struct {
	Status int
	URL    string
	// Lines are up to Shape.Results `title · url · snippet` lines. Empty when Refused says
	// why.
	Lines []string
	// Refused is the tool's own sentence for a page that carried no results: a refusal, an
	// anomaly page, or an honest nothing. A caller shows it rather than an empty list, which
	// a model reads as "the web has nothing on this" and fills with a guess.
	Refused string
	// Outcome classifies this same answer for the counter, one of the Outcome* constants
	// below. Decided here rather than re-derived from Refused's prose, so a wording change
	// to the sentence a model reads never silently changes what gets counted.
	Outcome  string
	TimedOut bool
}

const (
	// searchUserAgent is a browser's, because DuckDuckGo answers a bare client with its
	// anomaly page. It names this product at the end, so the far side can tell who asked.
	searchUserAgent = "Mozilla/5.0 (Macintosh) OpenAssist/1.0"
)

// The outcome ids a `broker-searched` audit row's `outcome` field can carry — the counter
// this file exists to feed. Four are decided in ReadResultPage, from the same anomaly check
// and the same result count that already choose the model's own sentence: OutcomeAnomaly is
// DDG's own markers, at any status; OutcomeRefused is a status other than 200 with no
// markers; OutcomeEmpty is a 200 with no markers and no parsed results — a layout change or
// a marker-less captcha page lands here too, indistinguishable from a real empty, which is
// why it is counted on its own rather than folded into OutcomeRefused; OutcomeOK is one
// result or more. A search that timed out never reaches ReadResultPage and is counted as
// OutcomeRefused: the engine did not answer, which is the same fact an ordinary refusal is.
//
// THE GATE THIS FEEDS: `GET /api/v1/audit`'s `counts.search.rate`, `(anomaly + empty) / total`,
// over at least 50 searches. Above 0.20 it is a signal to propose one second search backend
// behind the identical card and rule — never an automatic backend, a human decision made from
// the number. At or below the line no second backend is needed. 0.20 is a first guess and is
// recalibrated once real counts are in, because a genuinely empty query inflates the same
// number a broken parser would.
const (
	OutcomeOK      = "ok"
	OutcomeAnomaly = "anomaly"
	OutcomeRefused = "refused"
	OutcomeEmpty   = "empty"
)

// Search sends one query to the decided search host and reads the result page.
//
// ONE GET, THROUGH `Fetch`, so the pinned dial, the private-address refusal, the size cap and
// the redirect bound are the fetch arm's own rather than a second copy of them. What differs
// is the one place Fetch refuses to go: this request carries the query in its URL, which is
// the content the owner was shown on the card and approved sending.
//
// A REDIRECT MAY NOT LEAVE THE SEARCH HOST. The query rides the first request only, and a
// search engine that bounces it elsewhere is sending it somewhere the card never named.
//
// THE PAGE SHAPE IS CHOSEN BY THE HOST. `lite.duckduckgo.com` serves `/lite/` with
// `result-link` rows; every other host is read as DuckDuckGo's `/html/` page, which is also
// the shape the journey's stub serves.
func Search(ctx context.Context, r SearchRequest) (SearchResult, error) {
	query := strings.TrimSpace(r.Query)
	if query == "" {
		return SearchResult{}, errors.New("a search with no query is not sent")
	}
	base, err := url.Parse(strings.TrimSpace(r.Base))
	if err != nil || base.Hostname() == "" {
		return SearchResult{}, fmt.Errorf("the search host %q could not be read as a url", r.Base)
	}
	if err := r.Limits.Shape.check(); err != nil {
		return SearchResult{}, err
	}
	host := base.Hostname()
	path := "/html/"
	if strings.HasPrefix(strings.ToLower(host), "lite.") {
		path = "/lite/"
	}
	target := url.URL{Scheme: base.Scheme, Host: base.Host, Path: path,
		RawQuery: url.Values{"q": {query}}.Encode()}

	fetched, err := Fetch(ctx, FetchRequest{
		URL: target.String(), Method: "GET", Timeout: r.Timeout, Limits: r.Limits, forbid: r.forbid,
		userAgent: searchUserAgent,
		Decide: func(next string) error {
			if egress.HostOf(next) != strings.ToLower(host) {
				return fmt.Errorf("the search engine redirected to %s, which is not the "+
					"search host the card named, so the query was not followed there", next)
			}
			return nil
		},
	})
	if err != nil {
		return SearchResult{}, err
	}
	out := SearchResult{Status: fetched.Status, URL: target.String(), TimedOut: fetched.TimedOut}
	if fetched.TimedOut {
		// THE ENGINE DID NOT ANSWER, the same fact an ordinary refusal states; ReadResultPage
		// is never called, so nothing here parsed a page it never received.
		out.Outcome = OutcomeRefused
		return out, nil
	}
	out.Lines, out.Refused, out.Outcome = ReadResultPage(fetched.Status, fetched.Body, r.Limits.Shape)
	return out, nil
}

var (
	// An anchor carrying a result link, in either page shape. `class` may sit before or
	// after `href`, and lite quotes with apostrophes.
	resultAnchor = regexp.MustCompile(
		`(?is)<a\b([^>]*\bclass=["'](?:result__a|result-link)["'][^>]*)>(.*?)</a>`)
	resultHref    = regexp.MustCompile(`(?is)\bhref=["']([^"']*)["']`)
	resultSnippet = regexp.MustCompile(
		`(?is)<(a|td)\b[^>]*\bclass=["'](?:result__snippet|result-snippet)["'][^>]*>(.*?)</(?:a|td)>`)
	anyTag     = regexp.MustCompile(`(?s)<[^>]*>`)
	whitespace = regexp.MustCompile(`\s+`)
)

// ReadResultPage turns a result page into lines, or into the sentence that says why there
// are none, and classifies which of the two — and which reason — for the counter.
// Standard library only: two page shapes, read by their class names.
//
// A RESULT IS PAIRED WITH THE SNIPPET BETWEEN IT AND THE NEXT RESULT, never with the n-th
// snippet on the page — a result with no snippet would otherwise shift every later one onto
// the wrong link.
func ReadResultPage(status int, body string, shape ResultShape) ([]string, string, string) {
	// THE ANOMALY PAGE'S OWN MARKERS, not the word: a query about anomaly detection returns
	// ordinary results whose snippets say "anomaly".
	anomaly := strings.Contains(body, "anomaly-modal") ||
		strings.Contains(body, "bots use DuckDuckGo too")
	refused := func() string {
		shape := ""
		if anomaly {
			shape = ", anomaly page"
		}
		return fmt.Sprintf("the search engine refused (HTTP %d%s); nothing was found, so "+
			"say so rather than guess", status, shape)
	}
	outcomeOf := func() string {
		if anomaly {
			return OutcomeAnomaly
		}
		return OutcomeRefused
	}
	if status != 200 {
		return nil, refused(), outcomeOf()
	}
	anchors := resultAnchor.FindAllStringSubmatchIndex(body, -1)
	var lines []string
	for i, at := range anchors {
		if len(lines) == shape.Results {
			break
		}
		attrs, inner := body[at[2]:at[3]], body[at[4]:at[5]]
		href := resultHref.FindStringSubmatch(attrs)
		if href == nil {
			continue
		}
		link := resultURL(href[1])
		if link == "" {
			continue
		}
		end := len(body)
		if i+1 < len(anchors) {
			end = anchors[i+1][0]
		}
		snippet := ""
		if found := resultSnippet.FindStringSubmatch(body[at[1]:end]); found != nil {
			snippet = clip(plain(found[2]), shape.Snippet)
		}
		line := clip(plain(inner), shape.Title) + " · " + link
		if snippet != "" {
			line += " · " + snippet
		}
		lines = append(lines, line)
	}
	if len(lines) == 0 && anomaly {
		return nil, refused(), OutcomeAnomaly
	}
	if len(lines) == 0 {
		return nil, "no results for that query", OutcomeEmpty
	}
	// DDG'S OWN MARKERS OUTRANK A RESULT COUNT. The tripwire is about DuckDuckGo pushing
	// back, not about whether it also happened to parse a result on the same page — the
	// text a model reads is unchanged (the results are still returned, nothing is refused),
	// but the row's outcome says `anomaly` here too, and `results` on that row still says
	// how many parsed.
	if anomaly {
		return lines, "", OutcomeAnomaly
	}
	return lines, "", OutcomeOK
}

// resultURL is where a result link actually goes: DuckDuckGo wraps each one in its own
// `/l/?uddg=<the real url>` redirect, and the model is shown the real one. Anything that is
// not an http(s) page after unwrapping — an ad's tracking link, a `javascript:` — is dropped.
func resultURL(href string) string {
	raw := html.UnescapeString(strings.TrimSpace(href))
	if strings.HasPrefix(raw, "//") {
		raw = "https:" + raw
	}
	parsed, err := url.Parse(raw)
	if err != nil {
		return ""
	}
	if wrapped := parsed.Query().Get("uddg"); wrapped != "" {
		if parsed, err = url.Parse(wrapped); err != nil {
			return ""
		}
	}
	if parsed.Scheme != "http" && parsed.Scheme != "https" || parsed.Hostname() == "" {
		return ""
	}
	if host := strings.ToLower(parsed.Hostname()); host == "duckduckgo.com" ||
		strings.HasSuffix(host, ".duckduckgo.com") {
		return ""
	}
	return parsed.String()
}

func plain(fragment string) string {
	text := html.UnescapeString(anyTag.ReplaceAllString(fragment, ""))
	return strings.TrimSpace(whitespace.ReplaceAllString(text, " "))
}

func clip(text string, limit int) string {
	runes := []rune(text)
	if len(runes) <= limit {
		return text
	}
	return strings.TrimSpace(string(runes[:limit-1])) + "…"
}
