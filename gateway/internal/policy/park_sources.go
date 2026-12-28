package policy

import (
	"slices"
	"strings"
)

// WHAT A RUN HAD READ WHEN IT PARKED (docs/specs/park-resume.md, "What the card says").
//
// The card in the morning says what the run read, and that has to last the run: `taintedSources` is cut at TaintTTL, twenty minutes, so a
// page read at minute 0 is gone from a call parked at minute 25, and a card that named no page would read as a clean run. So a task's trace
// also keeps a run-long list of names (at most maxRunReads, in memory, until the run's session is released), and the park takes that list with
// the session's posture flags, which have no TTL. After a restart the names may be lost and the flags are not, so a run that read anything
// says so even with no name. Empty sources never proves a clean run: retrieval and a compromised agent leave none, so the list is display only
// and nothing is decided on it.

// maxRunReads bounds the names kept for one run.
const maxRunReads = 20

// runReadLog is the names one task trace read, in the order first read.
type runReadLog struct {
	names []string
	at    int64 // unix millis, runGrantClock(): the last read, so a log nobody released goes after TaskGrantTTL
}

// runReads is guarded by taintMu, like the store beside it.
var runReads = map[string]*runReadLog{}

// noteRunReadLocked remembers that a task's trace read `tool` naming `what`. Caller holds taintMu. Only a task's occurrence is listed: a
// chat's reads live in its session posture and its trace entries.
func noteRunReadLocked(trace, tool, what string) {
	if !strings.HasPrefix(trace, TaskLegPrefix) {
		return
	}
	now := runGrantClock().UnixMilli()
	cutoff := runGrantClock().Add(-TaskGrantTTL).UnixMilli()
	for t, log := range runReads {
		if log.at < cutoff {
			delete(runReads, t)
		}
	}
	label := readLabel(tool, what)
	log := runReads[trace]
	if log == nil {
		log = &runReadLog{}
		runReads[trace] = log
	}
	log.at = now
	for _, have := range log.names {
		if have == label {
			return
		}
	}
	if len(log.names) < maxRunReads {
		log.names = append(log.names, label)
	}
}

// readLabel is how a source reads on a card: "tool" or "tool what", as taintedSources renders it.
func readLabel(tool, what string) string {
	if what != "" {
		return tool + " " + what
	}
	return tool
}

// forgetRunReadsLocked drops the run-long list a released key names: the trace itself, or the task session built from it
// (`session:task:<name>:<trace>`, TaskSessionKey). Caller holds taintMu.
func forgetRunReadsLocked(key string) {
	delete(runReads, key)
	if rest, ok := strings.CutPrefix(key, sessionKeyPrefix+"task:"); ok {
		if _, trace, found := strings.Cut(rest, ":"); found {
			delete(runReads, trace)
		}
	}
}

// ParkSources is what the run had read when it parked, for the card: the names (the run-long list first, then what is still live in the
// ledger), and the session's posture flags. The names go on a morning card and into a file, so each is a masked label (maskedLabel), the same one a
// private-data card's From line is: a query that carried an ID is never listed with the ID.
func ParkSources(trace string) (names []string, memory, internet bool) {
	live := taintedSources(trace)
	taintMu.Lock()
	if log := runReads[trace]; log != nil {
		names = append(names, log.names...)
	}
	taintMu.Unlock()
	for _, label := range live {
		if len(names) >= maxRunReads {
			break
		}
		seen := false
		for _, have := range names {
			if have == label {
				seen = true
			}
		}
		if !seen {
			names = append(names, label)
		}
	}
	memory, internet = SessionPostureOf(trace)
	masked := make([]string, 0, len(names))
	for _, name := range names {
		name = maskedLabel(name)
		if !slices.Contains(masked, name) {
			masked = append(masked, name)
		}
	}
	return masked, memory, internet
}
