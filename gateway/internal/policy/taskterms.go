package policy

import (
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
	"math"
	"os"
	"path/filepath"
	"regexp"
	"sort"
	"strings"
	"sync"
	"time"
)

// TASK TERMS (docs/specs/3-gateway.md, "Task terms"). A standing task the owner wrote runs as itself, `task:<name>`, under terms the owner agreed on a
// card and the console wrote to /policy/task-terms.json, which only the console mounts read-write. The sentinel takes a task's existence and its
// instructions from that file at mint, never from the begin body or from `/data` (the agent can write `authored-tasks.json`, so it carries no
// power): a task with no entry mints nothing, the instructions in the entry count as the owner's words for the run, and an entry that names a
// hard line fails that task's mint, loudly, while the rest of the file and every reload are unaffected.

// TaskTermsConfig is the policy's `task_terms`: where the console writes the terms. Absent, no task can be minted.
type TaskTermsConfig struct {
	Path string `json:"path"`
}

// TaskPrincipalPrefix starts the principal a task is minted: task:<name>.
const TaskPrincipalPrefix = "task:"

// TaskTerm is one task's entry. Only a mark class can be pre-allowed in a term: the hard lines never load.
type TaskTerm struct {
	Name         string     `json:"name"`
	Instructions string     `json:"instructions"`
	Schedule     string     `json:"schedule,omitempty"`
	BudgetUSD    *float64   `json:"budget_usd,omitempty"`
	PreAllows    []PreAllow `json:"pre_allows,omitempty"`
}

// DefaultTaskBudgetUSD is what one run of a task may spend on a metered model when its terms name no budget. A budget of 0 is a task that stays on
// this machine; it is the owner's to write, so absent and zero are different (the field is a pointer).
const DefaultTaskBudgetUSD = 0.50

// Budget is the most one run of the task, with all its children, may spend on a metered model.
func (t TaskTerm) Budget() float64 {
	if t.BudgetUSD == nil {
		return DefaultTaskBudgetUSD
	}
	return *t.BudgetUSD
}

// PreAllow is a standing yes for this task alone: the marks of one class (`name`, `email`, `phrase`, `number`) may be in what it searches, reads
// and sends without a card.
type PreAllow struct {
	Mark string `json:"mark"`
}

// markClassOfPreAllow maps a pre-allow's class to the contract's mark class byte.
var markClassOfPreAllow = map[string]byte{"name": 'n', "email": 'e', "phrase": 'p', "number": 'd'}

// hardLines are what a task's terms can never pre-allow: a key naming one of them fails the task's mint. The list is closed, and so is the
// pre-allow object: any key that is not `mark` fails too.
var hardLines = []string{"draft", "send", "delete", "purchase", "install", "connection", "head_edit", "id", "credential"}

// ErrNoTerms is a task the terms file does not name; any other error is a task whose entry cannot load.
var ErrNoTerms = errors.New("no terms for this task")

var taskName = regexp.MustCompile(`^[a-z][a-z0-9_]{0,39}$`)

// parseTerms reads the file's entries, each on its own: an entry that cannot load is an error kept against its name, and the others are
// unaffected. The file itself must be a JSON object with a `tasks` array; one that is not reads as empty.
func parseTerms(raw []byte) (ok map[string]TaskTerm, bad map[string]error) {
	ok, bad = map[string]TaskTerm{}, map[string]error{}
	var file struct {
		Tasks []json.RawMessage `json:"tasks"`
	}
	if json.Unmarshal(raw, &file) != nil {
		return ok, bad
	}
	for _, entry := range file.Tasks {
		var named struct {
			Name string `json:"name"`
		}
		if json.Unmarshal(entry, &named) != nil || !taskName.MatchString(named.Name) {
			continue // an entry with no usable name names no task
		}
		term, err := parseTerm(entry)
		if err != nil {
			bad[named.Name] = err
			delete(ok, named.Name)
			continue
		}
		if _, dup := ok[named.Name]; dup || bad[named.Name] != nil {
			bad[named.Name] = fmt.Errorf("terms for %q appear twice", named.Name)
			delete(ok, named.Name)
			continue
		}
		ok[named.Name] = term
	}
	return ok, bad
}

func parseTerm(entry json.RawMessage) (TaskTerm, error) {
	var loose struct {
		PreAllows []map[string]json.RawMessage `json:"pre_allows"`
	}
	_ = json.Unmarshal(entry, &loose)
	for _, allow := range loose.PreAllows {
		keys := make([]string, 0, len(allow))
		for key := range allow {
			keys = append(keys, key)
		}
		sort.Strings(keys)
		for _, key := range keys {
			for _, line := range hardLines {
				if key == line {
					return TaskTerm{}, fmt.Errorf("its terms pre-allow %q, which is a hard line: a task never carries one", key)
				}
			}
			if key != "mark" {
				return TaskTerm{}, fmt.Errorf("its terms pre-allow %q, which is not a mark class", key)
			}
		}
	}
	var term TaskTerm
	dec := json.NewDecoder(bytes.NewReader(entry))
	dec.DisallowUnknownFields()
	if err := dec.Decode(&term); err != nil {
		return TaskTerm{}, fmt.Errorf("its terms cannot be read: %v", err)
	}
	if strings.TrimSpace(term.Instructions) == "" {
		return TaskTerm{}, errors.New("its terms carry no instructions")
	}
	if term.BudgetUSD != nil && (*term.BudgetUSD < 0 || math.IsNaN(*term.BudgetUSD) || math.IsInf(*term.BudgetUSD, 0)) {
		return TaskTerm{}, errors.New("its budget is not a number of dollars, zero or more")
	}
	for _, allow := range term.PreAllows {
		if _, known := markClassOfPreAllow[allow.Mark]; !known {
			return TaskTerm{}, fmt.Errorf("its terms pre-allow the mark class %q, which is not name, email, phrase or number", allow.Mark)
		}
	}
	return term, nil
}

// termsCache holds the file in force, one per process, re-read when its size or time changes (looked at every few seconds), like the marks.
var termsCache termsState

type termsState struct {
	sync.Mutex
	path    string
	stamp   string
	checked time.Time
	ok      map[string]TaskTerm
	bad     map[string]error
}

// termsInForce is the parsed terms at path. A file that cannot be read has no tasks.
func termsInForce(path string) (map[string]TaskTerm, map[string]error) {
	c := &termsCache
	c.Lock()
	defer c.Unlock()
	now := runGrantClock()
	if since := now.Sub(c.checked); since >= marksRecheck || since < 0 || c.ok == nil || c.path != path {
		c.checked, c.path = now, path
		stamp := path
		if st, err := os.Stat(path); err == nil {
			stamp += fmt.Sprint(" ", st.Size(), st.ModTime().UnixNano())
		}
		if stamp != c.stamp || c.ok == nil {
			c.stamp = stamp
			c.ok, c.bad = map[string]TaskTerm{}, map[string]error{}
			if raw, err := os.ReadFile(path); err == nil {
				c.ok, c.bad = parseTerms(raw)
			}
		}
	}
	return c.ok, c.bad
}

// TaskTermsFor is the terms the console wrote for the named task, or ErrNoTerms, or the reason its entry cannot load.
func (p *Policy) TaskTermsFor(name string) (TaskTerm, error) {
	if p.TaskTerms == nil || !taskName.MatchString(name) {
		return TaskTerm{}, ErrNoTerms
	}
	ok, bad := termsInForce(p.TaskTerms.Path)
	if err := bad[name]; err != nil {
		return TaskTerm{}, fmt.Errorf("task %q: %w", name, err)
	}
	term, found := ok[name]
	if !found {
		return TaskTerm{}, ErrNoTerms
	}
	return term, nil
}

// TaskTermsUnreadable is why the terms file cannot be read the way the console writes it, or nil. A file that is not there is a console that has agreed to
// no task yet, and a task it does not name is a task that was removed; a file that is there and cannot be read, or is not a JSON object, is not the same
// thing, and `termsInForce` reads both as "no tasks". Asked only where a refusal has to tell the owner which it is (the mint of a parked call).
func (p *Policy) TaskTermsUnreadable() error {
	if p.TaskTerms == nil {
		return nil
	}
	raw, err := os.ReadFile(p.TaskTerms.Path)
	if errors.Is(err, os.ErrNotExist) {
		return nil
	}
	if err != nil {
		return err
	}
	var file struct {
		Tasks []json.RawMessage `json:"tasks"`
	}
	if err := json.Unmarshal(raw, &file); err != nil {
		return fmt.Errorf("the terms file is not a JSON object: %w", err)
	}
	return nil
}

// TaskSessionKey is the session a task's run is bound to: its own, per run, so the words it holds (its instructions) and what it has read end
// with the run and never carry from one night's run to the next.
func TaskSessionKey(name, trace string) string { return "task:" + name + ":" + trace }

// taskAllowsMark reports whether the named task's terms pre-allow the marks of this class. A task whose entry cannot load allows nothing.
func (p *Policy) taskAllowsMark(principal string, class byte) bool {
	name, isTask := strings.CutPrefix(principal, TaskPrincipalPrefix)
	if !isTask {
		return false
	}
	term, err := p.TaskTermsFor(name)
	if err != nil {
		return false
	}
	for _, allow := range term.PreAllows {
		if markClassOfPreAllow[allow.Mark] == class {
			return true
		}
	}
	return false
}

// validateTaskTerms: the path is absolute.
func (p *Policy) validateTaskTerms() error {
	if p.TaskTerms != nil && !filepath.IsAbs(p.TaskTerms.Path) {
		return fmt.Errorf("task_terms.path must be an absolute path, got %q", p.TaskTerms.Path)
	}
	return nil
}

// ForgetTaskTermsForTest drops the terms in force so the next look re-reads the file. Only for tests.
func ForgetTaskTermsForTest() { termsCache = termsState{} }

// ValidateTaskTermsForTest is validateTaskTerms for a test in another package.
func (p *Policy) ValidateTaskTermsForTest() error { return p.validateTaskTerms() }
