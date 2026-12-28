package policy

import (
	"fmt"
	"regexp"
	"sort"
	"time"
)

// Job is one entry of policy.json's `jobs` block: the manifest a scheduled job is minted its own
// principal from. Scope names an entry of `scopes`; TTLSecsMax is the longest a capability minted
// for this job lives, whatever the caller asked for.
type Job struct {
	Scope      string `json:"scope"`
	TTLSecsMax int    `json:"ttl_secs_max"`
	// Outbound is the outbound calls this job's principal, and no other, may make (jobegress.go).
	Outbound []JobEgress `json:"outbound,omitempty"`
	// Reads is the audit reads this job's principal, and no other, may make (jobread.go).
	Reads []JobRead `json:"reads,omitempty"`
	// RootOnly refuses a mint that names a parent, so no other run's lineage or taint reaches it.
	RootOnly bool `json:"root_only,omitempty"`
}

// jobName is what a job may be called: it becomes the tail of the principal `job:<name>`, so it is
// one lower-case word with no colon, space or slash a log line or a path could be split on.
var jobName = regexp.MustCompile(`^[a-z][a-z0-9_-]{0,63}$`)

// validateJobs refuses a manifest naming a scope this policy does not define, a non-positive
// ttl_secs_max, or a name that cannot be a principal, naming the key. Run by LoadPolicy after the
// scopes are validated, so startup and /reload hold a file to the same bar. An absent block is no
// jobs: a deployed policy without it still loads, and no job can be minted.
func (p *Policy) validateJobs() error {
	names := make([]string, 0, len(p.Jobs))
	for name := range p.Jobs {
		names = append(names, name)
	}
	sort.Strings(names)
	for _, name := range names {
		job := p.Jobs[name]
		key := fmt.Sprintf("jobs.%s", name)
		if !jobName.MatchString(name) {
			return fmt.Errorf("jobs names %q, which cannot be the tail of a job:<name> principal "+
				"(a lower-case word of letters, digits, '-' and '_')", name)
		}
		if _, ok := p.Scopes[job.Scope]; !ok {
			return fmt.Errorf("%s.scope names %q, which is not an entry of scopes", key, job.Scope)
		}
		if job.TTLSecsMax <= 0 || job.TTLSecsMax > MaxTTLSecs {
			return fmt.Errorf("%s.ttl_secs_max is required and must be an integer from 1 to %d, got %d",
				key, MaxTTLSecs, job.TTLSecsMax)
		}
		if err := p.validateJobEgress(name, job); err != nil {
			return err
		}
		if err := p.validateJobReads(name, job); err != nil {
			return err
		}
	}
	return nil
}

// JobPrincipalPrefix starts the principal a job is minted: job:<name>, the vocabulary
// the console's audit rows name a job by (core/security/audit.py).
const JobPrincipalPrefix = "job:"

// MintJob answers the principal, scope and longest ttl a capability for the named job is minted
// with. ok is false for a name the policy's jobs do not declare, and nothing is minted for it.
func (p *Policy) MintJob(name string) (principal, scope string, ttlMax time.Duration, ok bool) {
	job, found := p.Jobs[name]
	if !found {
		return "", "", 0, false
	}
	return JobPrincipalPrefix + name, job.Scope, time.Duration(job.TTLSecsMax) * time.Second, true
}

// MaxTTLSecs is the most any ttl key of the policy may say: a day, far under what a time.Duration
// holds, so a typo cannot overflow into a negative or immortal capability.
const MaxTTLSecs = 86400

// MaxJobReadDaysBack is the most days back any job read may reach: a year, so a typo cannot ask for a window
// no log holds.
const MaxJobReadDaysBack = 365

// DefaultTurnTTLSecsMax is the ceiling on a /turns/begin ttl when the policy says none: the
// longest ask core makes (a routed job's max_wall_clock_s of 1800 plus the relay's 60-second
// margin is 1860; a handler job asks 1800), rounded up to an hour. tests/gateway pins the fit.
const DefaultTurnTTLSecsMax = 3600

// TurnTTLMax is the ceiling on the ttl any /turns/begin may ask for.
func (p *Policy) TurnTTLMax() time.Duration {
	if p.TurnTTLSecsMax == nil {
		return DefaultTurnTTLSecsMax * time.Second
	}
	return time.Duration(*p.TurnTTLSecsMax) * time.Second
}
