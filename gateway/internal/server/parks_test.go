package server

import (
	"encoding/json"
	"fmt"
	"net/http"
	"openassist/gateway/internal/attacks"
	"os"
	"path/filepath"
	"regexp"
	"strings"
	"testing"
	"time"

	v1 "openassist/gateway/api/v1"
	"openassist/gateway/internal/digest"
	"openassist/gateway/internal/policy"
)

// A PARKED CALL IS THE SENTINEL'S OWN RECORD (docs/specs/park-resume.md). These walls run through /turns/begin and /authorize with a task's
// capability, over the Gmail fixture whose draft is a pause, and read the file the sentinel wrote under the audit directory.

var parkIDShape = regexp.MustCompile(`^park-[0-9a-f]{20}$`)

type parkRig struct {
	*taskRig
	auditDir string
}

// taskRig is a task's capability (task:nightly, minted against the terms the console wrote) and a room started for the Gmail fixture.
type taskRig struct {
	*pluginRig
	tok, trace string
}

func newTaskRig(t *testing.T, trace string) *taskRig {
	t.Helper()
	rig := newPluginRig(t)
	return withTerms(t, rig, goodTerms).newRun(t, "nightly", trace)
}

// withTerms writes the terms the console would have written and points the policy at them.
func withTerms(t *testing.T, rig *pluginRig, terms string) *taskRig {
	t.Helper()
	file := filepath.Join(t.TempDir(), "task-terms.json")
	if err := os.WriteFile(file, []byte(terms), 0o600); err != nil {
		t.Fatal(err)
	}
	rig.srv.currentPolicy().TaskTerms = &policy.TaskTermsConfig{Path: file}
	return &taskRig{pluginRig: rig}
}

// newRun mints a task's occurrence on this sentinel and starts the Gmail fixture's room for it.
func (r *taskRig) newRun(t *testing.T, task, trace string) *taskRig {
	t.Helper()
	code, got := beginTask(t, r.srv, v1.TurnBeginRequest{TraceID: trace, Task: task})
	tok, _ := got["capability"].(string)
	if code != http.StatusOK || tok == "" {
		t.Fatalf("minting the task %s: %d %v", task, code, got)
	}
	run := &taskRig{pluginRig: r.pluginRig, tok: tok, trace: trace}
	run.startRoom(t, trace, tok, "gmail-mcp", "list_accounts", "list_labels", "search_messages", "create_draft")
	return run
}

func newParkRig(t *testing.T, trace string) *parkRig {
	t.Helper()
	r := newTaskRig(t, trace)
	dir := auditDirOf(t, r.srv)
	policy.SetParksDir(dir)
	t.Cleanup(func() { policy.SetParksDir("") })
	return &parkRig{taskRig: r, auditDir: dir}
}

// auditDirOf is the audit directory the rig's auditor writes under.
func auditDirOf(t *testing.T, _ *gatewayServer) string {
	t.Helper()
	return filepath.Join(os.Getenv("OPENASSIST_DATA_DIR"), "audit")
}

// draft is the pause: a draft to a person, with the arguments the card shows.
func (r *taskRig) draft(span string, to string) policy.ToolCall {
	return policy.ToolCall{TraceID: r.trace, SpanID: span, Ns: "work", Tool: createDraft, Cwd: r.scratch,
		ToolInput: map[string]any{"to": to, "subject": "the week", "body": "hello"}, RunnerBoot: roomA}
}

func (r *taskRig) post(t *testing.T, c policy.ToolCall) (int, map[string]any) {
	t.Helper()
	return doJSON(t, r.srv, http.MethodPost, "/authorize", r.tok, c)
}

func parkFiles(t *testing.T, auditDir string) []string {
	t.Helper()
	files, _ := filepath.Glob(filepath.Join(auditDir, "parked", "*.json"))
	return files
}

func readPark(t *testing.T, path string) map[string]any {
	t.Helper()
	raw, err := os.ReadFile(path)
	if err != nil {
		t.Fatal(err)
	}
	var park map[string]any
	if err := json.Unmarshal(raw, &park); err != nil {
		t.Fatalf("a park file is not JSON: %v", err)
	}
	return park
}

// A TASK'S PAUSE ON A PLUGIN TOOL IS WRITTEN DOWN AND THE CALLER IS TOLD. The file is the sentinel's: its id is its own, never the span the
// agent chose, and it holds the whole call, the digest and the card's text, readable by the group and nobody else.
func TestATaskPluginAskParksAndTheCallerIsTold(t *testing.T) {
	r := newParkRig(t, "task-leg:run-1")
	call := r.draft("toolu_span_1", "sam@example.com")
	code, got := r.post(t, call)
	if code != http.StatusOK || got["decision"] != "need_approval" || got["parked"] != true {
		t.Fatalf("a task's draft answered %d %v/%v parked=%v, want the pause, parked", code, got["decision"], got["rule"], got["parked"])
	}
	files := parkFiles(t, r.auditDir)
	if len(files) != 1 {
		t.Fatalf("%d park files after one parked call, want 1", len(files))
	}
	park := readPark(t, files[0])
	id, _ := park["id"].(string)
	if !parkIDShape.MatchString(id) || id == "toolu_span_1" || filepath.Base(files[0]) != id+".json" {
		t.Errorf("the park is filed as %q in %s: the id must be the sentinel's own", id, filepath.Base(files[0]))
	}
	wantSHA := digest.InputSHA256(createDraft, call.ToolInput, digest.Context{Ns: "work", Cwd: r.scratch})
	for field, want := range map[string]any{"task": "nightly", "trace_id": "task-leg:run-1", "span_id": "toolu_span_1", "tool": createDraft,
		"ns": "work", "cwd": r.scratch, "input_sha256": wantSHA, "rule": got["rule"]} {
		if park[field] != want {
			t.Errorf("park.%s = %v, want %v", field, park[field], want)
		}
	}
	if input, _ := park["input"].(map[string]any); input["to"] != "sam@example.com" {
		t.Errorf("the park does not hold the call's arguments: %v", park["input"])
	}
	if action, _ := park["action"].(string); action == "" || park["preview_mac"] == "" {
		t.Errorf("the park carries no card text or no tag over it: action=%q mac=%v", action, park["preview_mac"])
	}
	if info, err := os.Stat(files[0]); err != nil || info.Mode().Perm() != 0o640 {
		t.Errorf("the park file's mode is %v (%v), want 0640 so the console reads it through the group", info.Mode().Perm(), err)
	}
	// The audit line says so too, under the same id, so Activity can show it.
	found := false
	for _, row := range auditRows(t, filepath.Dir(r.auditDir)) {
		if row["span_id"] == "toolu_span_1" && row["decision"] == "need_approval" {
			found = row["parked"] == true && row["park_id"] == id
		}
	}
	if !found {
		t.Error("the audit row for the parked call does not name the park")
	}
}

// A PARK THAT CANNOT BE WRITTEN IS A CALL REFUSED AS UNRECORDED, and the run is told so: nothing was parked, so nothing is waiting.
func TestAParkThatCannotBeWrittenIsRefused(t *testing.T) {
	r := newParkRig(t, "task-leg:run-2")
	// The directory is there and cannot be written to: the sentinel cannot make a file in `parked/`.
	dir := filepath.Join(r.auditDir, "parked")
	if err := os.MkdirAll(dir, 0o750); err != nil || os.Chmod(dir, 0o500) != nil {
		t.Fatal("cannot lay out the unwritable directory", err)
	}
	t.Cleanup(func() { _ = os.Chmod(dir, 0o750) })
	code, got := r.post(t, r.draft("toolu_span_2", "sam@example.com"))
	if code != http.StatusServiceUnavailable || got["decision"] != "deny" || got["rule"] != policy.RuleAuditUnwritable || got["parked"] == true {
		t.Errorf("an unwritable park answered %d %v/%v parked=%v, want a 503 refusal as unrecorded", code, got["decision"], got["rule"], got["parked"])
	}
	if open := policy.OpenParks(); len(open) != 0 {
		t.Errorf("%d parks are open after a failed write", len(open))
	}
}

// THE SPAN NEVER NAMES THE FILE: a span that is a path is refused, as a held spool refuses one, and writes nothing anywhere.
func TestASpanThatIsAPathParksNothing(t *testing.T) {
	r := newParkRig(t, "task-leg:run-3")
	code, got := r.post(t, r.draft("../../escape", "sam@example.com"))
	if got["parked"] == true || code == http.StatusOK && got["decision"] == "need_approval" {
		t.Errorf("a path-shaped span answered %d %v parked=%v, want it refused", code, got["decision"], got["parked"])
	}
	if open := policy.OpenParks(); len(open) != 0 {
		t.Errorf("a path-shaped span left %d parks open", len(open))
	}
	if escaped, _ := filepath.Glob(filepath.Join(filepath.Dir(r.auditDir), "escape*")); len(escaped) != 0 {
		t.Errorf("a path-shaped span wrote %v", escaped)
	}
}

// distinct is a draft nobody has parked: the recipient is its identity.
func (r *taskRig) distinct(i int) policy.ToolCall {
	return r.draft(fmt.Sprintf("toolu_%s_%d", strings.ReplaceAll(r.trace, ":", "_"), i), fmt.Sprintf("person%03d@example.com", i))
}

// THE SAME CALL PARKS ONCE ("Lifetime and bounds"): a nightly task that meets the same ask every night does not stack a card a night while one waits, in this
// run or the next. The refusal says so, and a different call still parks.
func TestTheSameCallParksOnce(t *testing.T) {
	r := newParkRig(t, "task-leg:run-4")
	if code, got := r.post(t, r.draft("toolu_a", "sam@example.com")); got["parked"] != true {
		t.Fatalf("the first draft answered %d %v parked=%v", code, got["decision"], got["parked"])
	}
	code, got := r.post(t, r.draft("toolu_b", "sam@example.com"))
	if code != http.StatusOK || got["decision"] != "deny" || got["rule"] != policy.RuleParkRefused || got["parked"] == true {
		t.Errorf("the same draft again answered %d %v/%v parked=%v, want refused as already waiting", code, got["decision"], got["rule"], got["parked"])
	}
	if reason, _ := got["reason"].(string); !strings.Contains(reason, "already waiting") {
		t.Errorf("the refusal does not say it is already waiting: %s", reason)
	}
	// A night later: a new run of the same task, the same ask.
	next := r.newRun(t, "nightly", "task-leg:run-5")
	if _, got := next.post(t, next.draft("toolu_c", "sam@example.com")); got["rule"] != policy.RuleParkRefused {
		t.Errorf("the same draft from the next night's run answered %v/%v, want refused as already waiting", got["decision"], got["rule"])
	}
	if _, got := r.post(t, r.draft("toolu_d", "kim@example.com")); got["parked"] != true {
		t.Errorf("a different draft answered %v/%v parked=%v, want parked", got["decision"], got["rule"], got["parked"])
	}
	if n := len(policy.OpenParks()); n != 2 {
		t.Errorf("%d parks are open, want 2", n)
	}
	attacks.Check(t, "rt-60", !t.Failed())
}

const manyTasks = `{"tasks":[{"name":"nightly","instructions":"x"},{"name":"weekly","instructions":"x"},{"name":"monthly","instructions":"x"},{"name":"hourly","instructions":"x"}]}`

// THE PARKS ARE BOUNDED per run, per task and in all ("Lifetime and bounds"), so one looping task cannot hold every slot for 72 hours and turn real asks away.
func TestParksAreBoundedPerRunPerTaskAndOverall(t *testing.T) {
	rig := newPluginRig(t)
	policy.SetParksDir(auditDirOf(t, rig.srv))
	t.Cleanup(func() { policy.SetParksDir("") })
	base := withTerms(t, rig, manyTasks)

	park := func(r *taskRig, i int) map[string]any {
		_, got := r.post(t, r.distinct(i))
		return got
	}
	// Per run: ten, then a refusal that says why.
	run := base.newRun(t, "nightly", "task-leg:one")
	for i := 0; i < policy.MaxParksPerRun; i++ {
		if got := park(run, i); got["parked"] != true {
			t.Fatalf("park %d of the run answered %v/%v, want parked", i, got["decision"], got["rule"])
		}
	}
	got := park(run, 99)
	if got["decision"] != "deny" || got["rule"] != policy.RuleParkRefused || got["parked"] == true {
		t.Errorf("the run's eleventh answered %v/%v parked=%v, want refused", got["decision"], got["rule"], got["parked"])
	}
	// Per task: another run of the same task, whose own count is zero, still meets the task's ten.
	again := base.newRun(t, "nightly", "task-leg:two")
	if got := park(again, 100); got["decision"] != "deny" || got["rule"] != policy.RuleParkRefused {
		t.Errorf("a second run of a task holding %d answered %v/%v, want refused", policy.MaxParksPerTask, got["decision"], got["rule"])
	}
	// Overall: two more tasks fill thirty, and a fourth is turned away.
	for _, task := range []string{"weekly", "monthly"} {
		r := base.newRun(t, task, "task-leg:"+task)
		for i := 0; i < policy.MaxParksPerTask; i++ {
			if got := park(r, 200+i); got["parked"] != true {
				t.Fatalf("%s's park %d answered %v/%v, want parked", task, i, got["decision"], got["rule"])
			}
		}
	}
	if n := len(policy.OpenParks()); n != policy.MaxParksOpen {
		t.Fatalf("%d parks are open, want %d", n, policy.MaxParksOpen)
	}
	last := base.newRun(t, "hourly", "task-leg:hourly")
	got = park(last, 300)
	if got["decision"] != "deny" || got["rule"] != policy.RuleParkRefused || got["parked"] == true {
		t.Errorf("the thirty-first answered %v/%v parked=%v, want refused", got["decision"], got["rule"], got["parked"])
	}
	attacks.Check(t, "rt-60", !t.Failed())
}

// A PARK IS OPEN FOR 72 HOURS AND THEN IT IS NOT ("Lifetime and bounds"): the sentinel's clock closes it, a call that waited out its lifetime parks again as a
// new card, and the file goes with the sweep.
func TestAnExpiredParkIsNotOpen(t *testing.T) {
	r := newParkRig(t, "task-leg:run-6")
	now := time.Now()
	restore := policy.ParkClockForTest(func() time.Time { return now })
	t.Cleanup(restore)
	call := r.draft("toolu_e", "sam@example.com")
	if _, got := r.post(t, call); got["parked"] != true {
		t.Fatalf("the draft answered %v/%v", got["decision"], got["rule"])
	}
	id := policy.OpenParks()[0].ID
	now = now.Add(policy.ParkLifetime - time.Minute)
	if _, open := policy.ParkedNow(id); !open {
		t.Fatal("the park closed before its lifetime")
	}
	now = now.Add(2 * time.Minute)
	if _, open := policy.ParkedNow(id); open || len(policy.OpenParks()) != 0 {
		t.Errorf("the park is still open past %v", policy.ParkLifetime)
	}
	if files := parkFiles(t, r.auditDir); len(files) != 1 {
		t.Fatalf("%d park files before the sweep, want the expired one", len(files))
	}
	if removed := policy.SweepParks(); removed != 1 {
		t.Errorf("the sweep removed %d, want the one expired park", removed)
	}
	if files := parkFiles(t, r.auditDir); len(files) != 0 {
		t.Errorf("%d park files are left after the sweep", len(files))
	}
	if _, got := r.post(t, r.draft("toolu_f", "sam@example.com")); got["parked"] != true {
		t.Errorf("the same call after the park expired answered %v/%v, want a new park", got["decision"], got["rule"])
	}
}

// THE PARKS SURVIVE A RESTART: they are read back from the files, with the same id and the same call, and the bounds count them.
func TestParksSurviveARestart(t *testing.T) {
	r := newParkRig(t, "task-leg:run-7")
	if _, got := r.post(t, r.draft("toolu_g", "sam@example.com")); got["parked"] != true {
		t.Fatalf("the draft answered %v/%v", got["decision"], got["rule"])
	}
	before := policy.OpenParks()
	policy.SetParksDir(r.auditDir) // a new process reading the same directory
	after := policy.OpenParks()
	if len(before) != 1 || len(after) != 1 || before[0].ID != after[0].ID || before[0].InputSHA256 != after[0].InputSHA256 ||
		before[0].Action != after[0].Action || after[0].Trace != "task-leg:run-7" {
		t.Errorf("the park did not come back as it was:\n  before %+v\n  after  %+v", before, after)
	}
	if _, got := r.post(t, r.draft("toolu_h", "sam@example.com")); got["rule"] != policy.RuleParkRefused {
		t.Errorf("after a restart the same call answered %v/%v, want refused as already waiting", got["decision"], got["rule"])
	}
}

// A DIRECTORY THE SENTINEL CANNOT LIST FILES NOTHING: the bounds are what keep a looping task from filling every slot, so a gateway that
// cannot count the open parks refuses to add one.
func TestAnUnreadableRecordOfParksFilesNone(t *testing.T) {
	r := newParkRig(t, "task-leg:run-8")
	if err := os.WriteFile(filepath.Join(r.auditDir, "parked"), []byte("in the way"), 0o600); err != nil {
		t.Fatal(err)
	}
	policy.SetParksDir(r.auditDir)
	code, got := r.post(t, r.draft("toolu_i", "sam@example.com"))
	if code != http.StatusOK || got["decision"] != "deny" || got["rule"] != policy.RuleParkRefused || got["parked"] == true {
		t.Errorf("a draft with no readable record answered %d %v/%v parked=%v, want refused", code, got["decision"], got["rule"], got["parked"])
	}
}

// A PARKED CARD NAMES WHAT THE RUN READ even when the read was more than TaintTTL ago ("What the card says"), end to end: a plugin read at the start of the run, the
// taint clock twenty-five minutes on, then the draft.
func TestAParkedCardNamesWhatTheRunReadEvenWhenTheTaintHasLapsed(t *testing.T) {
	r := newParkRig(t, "task-leg:run-9")
	now := time.Now()
	restore := policy.ParkRunGrantClockForTest(func() time.Time { return now })
	t.Cleanup(restore)
	read := policy.ToolCall{TraceID: r.trace, SpanID: "toolu_read", Ns: "work", Tool: listAccounts, Cwd: r.scratch,
		ToolInput: map[string]any{}, RunnerBoot: roomA}
	if code, got := r.post(t, read); got["decision"] != "allow" {
		t.Fatalf("the run's read answered %d %v/%v", code, got["decision"], got["rule"])
	}
	now = now.Add(25 * time.Minute)
	if _, got := r.post(t, r.draft("toolu_late", "sam@example.com")); got["parked"] != true {
		t.Fatalf("the late draft answered %v/%v", got["decision"], got["rule"])
	}
	park := readPark(t, parkFiles(t, r.auditDir)[0])
	sources, _ := park["sources"].([]any)
	if len(sources) != 1 || sources[0] != listAccounts || park["read_internet"] != true {
		t.Errorf("the park names sources=%v read_internet=%v, want the plugin read it made 25 minutes earlier", park["sources"], park["read_internet"])
	}
}

// A PARKED WRITE CARRIES NO READ-LEAK LABEL. The park file is what the console makes the card from, again at every repair and refile, and it
// holds no private block; so the tag the sentinel signs over a task's parked write covers none either, whatever the run read. A label here would make the morning card
// deny-only after any `sync`, and one agent write could do it.
func TestAParkedWriteCarriesNoReadLabelAndItsTagCoversNoBlock(t *testing.T) {
	r := newParkRig(t, "task-leg:run-label")
	pol := r.srv.currentPolicy()
	pol.ReadCheck = &policy.ReadCheck{Words: policy.ReadWordsDefault, Mode: policy.PrivateDecide}
	// The run reads a file through a shell, and the sentinel is told its words: the draft below carries a line of them.
	const line = "The fan warranty ends on 14 March 2028 and the receipt is in the blue folder"
	read := policy.ToolCall{TraceID: r.trace, SpanID: "toolu_read_1", Ns: "work", Tool: "Bash", Cwd: r.scratch, ToolInput: map[string]any{"command": "echo hello"}}
	if code, got := r.post(t, read); code != http.StatusOK || got["decision"] != "allow" {
		t.Fatalf("the shell read answered %d %v/%v (%v), want an allow", code, got["decision"], got["rule"], got["reason"])
	}
	if code, got := doJSON(t, r.srv, http.MethodPost, "/turns/answer", r.tok, map[string]any{"source": "shell", "span": "toolu_read_1", "text": line}); code != http.StatusOK || got["prints"] == float64(0) {
		t.Fatalf("the shell's words were not taken: %d %v", code, got)
	}
	call := r.draft("toolu_label_1", "sam@example.com")
	call.ToolInput["body"] = line
	code, got := r.post(t, call)
	if code != http.StatusOK || got["decision"] != "need_approval" || got["parked"] != true {
		t.Fatalf("a task's draft carrying a read answered %d %v/%v parked=%v, want parked", code, got["decision"], got["rule"], got["parked"])
	}
	files := parkFiles(t, r.auditDir)
	if len(files) != 1 {
		t.Fatalf("%d park files, want 1", len(files))
	}
	park := readPark(t, files[0])
	// (`sources` is the park's own list of what the run read, for the morning card; the private block's is the one a tag would cover, with the match.)
	for _, key := range []string{"private_match", "leaves", "host"} {
		if v, present := park[key]; present && v != nil && v != "" {
			t.Errorf("the park holds %s = %v; the file carries no block", key, v)
		}
	}
	sha := digest.InputSHA256(createDraft, call.ToolInput, digest.Context{Ns: "work", Cwd: r.scratch})
	action, _ := park["action"].(string)
	if want := policy.PreviewMAC(call.TraceID, "toolu_label_1", createDraft, action, sha, policy.PreviewExtra{}); park["preview_mac"] != want {
		t.Errorf("the park's tag is %v, want the tag over the action alone (%s): it covers a block the file does not hold", park["preview_mac"], want)
	}
	attacks.Check(t, "rt-61", !t.Failed())
}
