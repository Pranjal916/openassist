package shell

import (
	"os"
	"os/exec"
	"path/filepath"
	"regexp"
	"strings"
	"testing"
	"time"
)

// THE ORACLE. The reader's claim about a line it reads to the end is that it named every program the line starts. This runs those lines in a real bash whose PATH holds only stubs that log
// their own name (and the real env, nice, xargs and find, which start the stubs), and fails when a stub the line never names was started.
func TestARealBashStartsOnlyTheProgramsTheReaderNamed(t *testing.T) {
	bash, err := exec.LookPath("bash")
	if err != nil {
		t.Skip("no bash")
	}
	bin := t.TempDir()
	logFile := filepath.Join(t.TempDir(), "log")
	stubs := strings.Fields("ls cat wc head grep sed awk sort git tar rg uniq cut tr jq mkdir cp mv touch")
	for _, name := range stubs {
		script := "#!/bin/sh\nbasename \"$0\" >> \"$STUB_LOG\"\n"
		if err := os.WriteFile(filepath.Join(bin, name), []byte(script), 0o755); err != nil {
			t.Fatal(err)
		}
	}
	for _, name := range strings.Fields("bash sh env nice xargs find basename dirname") {
		if real, err := exec.LookPath(name); err == nil {
			_ = os.Symlink(real, filepath.Join(bin, name))
		}
	}
	for _, line := range fixtureLines(t, "oracle.txt") {
		if v := readsStrict(line); v.Paused {
			t.Errorf("%q: the reader paused with %s", line, v.ID())
			continue
		}
		_ = os.WriteFile(logFile, nil, 0o600)
		cmd := exec.Command(bash, "-c", line)
		cmd.Dir = t.TempDir()
		_ = os.WriteFile(filepath.Join(cmd.Dir, "f"), []byte("x\n"), 0o600)
		cmd.Env = []string{"PATH=" + bin, "HOME=" + cmd.Dir, "STUB_LOG=" + logFile, "TMPDIR=" + cmd.Dir}
		cmd.Stdin = strings.NewReader("a\n")
		done := make(chan struct{})
		go func() { _ = cmd.Run(); close(done) }()
		select {
		case <-done:
		case <-time.After(10 * time.Second):
			_ = cmd.Process.Kill()
			t.Errorf("%q: still running after 10s", line)
			continue
		}
		data, _ := os.ReadFile(logFile)
		started := strings.Fields(string(data))
		if len(started) == 0 {
			t.Errorf("%q: no stub started, so the line proves nothing (a real tool it needs may be missing here)", line)
		}
		for _, name := range started {
			if !regexp.MustCompile(`\b` + regexp.QuoteMeta(name) + `\b`).MatchString(line) {
				t.Errorf("%q: started %s, which the line never names", line, name)
			}
		}
	}
}
