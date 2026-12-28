package main

import (
	"os"
	"strings"
	"testing"
)

// codeLine is the index of the first line of main.go that holds needle outside a comment, or -1.
func codeLine(lines []string, needle string) int {
	for i, line := range lines {
		if strings.Contains(line, needle) && !strings.HasPrefix(strings.TrimSpace(line), "//") {
			return i
		}
	}
	return -1
}

// The retired bridge token is removed from /audit by the guard's own start-up, the only
// production path that can: the door's mount of /audit is read-only and the room does not mount
// it. A start-up that no longer called it would leave an upgraded stack's bearer file on the
// ledger volume with every unit test green.
func TestTheGuardForgetsTheRetiredBridgeTokenAtStartupAfterTheAuditorOpens(t *testing.T) {
	src, err := os.ReadFile("main.go")
	if err != nil {
		t.Fatal(err)
	}
	lines := strings.Split(string(src), "\n")
	opened := codeLine(lines, "audit.NewAuditor(")
	forgot := codeLine(lines, "audit.ForgetBridgeToken(*auditDir)")
	if opened < 0 || forgot < 0 {
		t.Fatalf("main.go no longer calls both (NewAuditor at line %d, ForgetBridgeToken at line %d)", opened, forgot)
	}
	if forgot < opened {
		t.Fatal("main.go forgets the bridge token before the auditor opens the audit directory")
	}
}
