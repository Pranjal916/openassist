package main

import (
	"os"
	"strings"
	"testing"
)

// The run grant's bound must be set before anything reads it. The taint ledger's eager load
// reads it (to drop what has expired) the moment a ledger file exists, so a restart with a
// ledger on disk panicked when the load came first.
func TestTheRunGrantBoundIsSetBeforeTheTaintLedgerLoads(t *testing.T) {
	src, err := os.ReadFile("main.go")
	if err != nil {
		t.Fatal(err)
	}
	s := string(src)
	set := strings.Index(s, "policy.SetRunGrantTTLSecs(")
	load := strings.Index(s, "policy.LoadTaintLedger()")
	if set < 0 || load < 0 {
		t.Fatalf("main.go no longer calls both (set at %d, load at %d)", set, load)
	}
	if set > load {
		t.Fatal("main.go loads the taint ledger before setting the run grant bound; a restart " +
			"with a ledger on disk panics")
	}
}
