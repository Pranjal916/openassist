package policy

import (
	"fmt"
	"strings"
	"time"
)

// A job principal's own read of the audit trail. `jobs.<name>.reads` lists the audit reads
// that job's principal, and no other caller, may make: a tool name, the streams it may name,
// and how many days back from today (UTC) a day may be. Today there is one,
// `jobs.security-reader.reads`, the nightly reader of the decision log. Like `outbound`
// (jobegress.go) it is decided on the capability's own principal and scope, which the sentinel
// stamps from the capability store, and the tool is on no global list.
//
// The scope is part of the ask: a stream the row does not list, or a day older than
// `days_back_max` or in the future, is a deny naming what was wrong. This is who may open the
// log and how far, not what it holds.

// JobRead is one audit read a job's principal may make.
type JobRead struct {
	Tool        string   `json:"tool"`
	Streams     []string `json:"streams"`
	DaysBackMax int      `json:"days_back_max"`
}

var jobReadNow = time.Now

func (p *Policy) validateJobReads(name string, job Job) error {
	for i, r := range job.Reads {
		at := fmt.Sprintf("jobs.%s.reads[%d]", name, i)
		if r.Tool == "" || len(r.Streams) == 0 {
			return fmt.Errorf("%s needs a tool and the streams it may read", at)
		}
		if r.DaysBackMax < 0 || r.DaysBackMax > MaxJobReadDaysBack {
			return fmt.Errorf("%s.days_back_max must be a whole number of days from 0 to %d, got %d", at, MaxJobReadDaysBack, r.DaysBackMax)
		}
		if def := p.Scopes[job.Scope]; !contains(def.Tools, r.Tool) {
			return fmt.Errorf("%s.tool %q must be listed by scope %q, which the job holds", at, r.Tool, job.Scope)
		}
		if contains(p.Allow, r.Tool) {
			return fmt.Errorf("%s.tool %q is on the global allow list, which would grant it to every caller", at, r.Tool)
		}
	}
	return nil
}

// jobToolDecision decides a call to a tool some job's row lists, an outbound call or an audit read, and
// reports false for every other tool.
func (p *Policy) jobToolDecision(c ToolCall) (Decision, bool) {
	switch {
	case p.isJobEgressTool(c.Tool):
		return p.jobEgressDecision(c), true
	case p.isJobReadTool(c.Tool):
		return p.jobReadDecision(c), true
	}
	return Decision{}, false
}

func (p *Policy) isJobReadTool(tool string) bool {
	for _, job := range p.Jobs {
		for _, r := range job.Reads {
			if r.Tool == tool {
				return true
			}
		}
	}
	return false
}

// jobReadDecision decides a call to a tool some job lists as a read. It always decides: an allow only for
// the listed principal under the scope it was minted with, naming a listed stream and a day in the row's
// window, declared by the ask; every other call is refused naming what was wrong.
func (p *Policy) jobReadDecision(c ToolCall) Decision {
	var row *JobRead
	if name, isJob := strings.CutPrefix(c.Principal, JobPrincipalPrefix); isJob {
		if job, ok := p.Jobs[name]; ok && c.Scope == job.Scope {
			for i := range job.Reads {
				if job.Reads[i].Tool == c.Tool {
					row = &job.Reads[i]
				}
			}
		}
	}
	if row == nil {
		who := c.Principal
		if who == "" {
			who = "a caller that presented no job capability"
		}
		return Decision{Decision: DecisionDeny, Rule: RuleToolNotAllowed, Reason: fmt.Sprintf(
			"tool %q is granted to the job principal whose row in config/policy.json lists it, and %s "+
				"is not that principal. The grant is not on the global allow list.", c.Tool, who)}
	}
	if !contains(c.DeclaredTools, c.Tool) {
		return Decision{Decision: DecisionDeny, Rule: RuleToolNotDeclared, Reason: fmt.Sprintf(
			"%q is a job's own call and must be declared by the ask (declared_tools); this ask declared %v",
			c.Tool, c.DeclaredTools)}
	}
	refuse := func(why string) Decision {
		return Decision{Decision: DecisionDeny, Rule: RuleScopeOutside,
			Reason: fmt.Sprintf("%s may call %q only within its audit scope: %s", c.Principal, c.Tool, why)}
	}
	stream, _ := c.ToolInput["stream"].(string)
	if !contains(row.Streams, stream) {
		return refuse(fmt.Sprintf("the stream %q is not one of %v", stream, row.Streams))
	}
	raw, _ := c.ToolInput["day"].(string)
	day, err := time.Parse("2006-01-02", raw)
	if err != nil {
		return refuse(fmt.Sprintf("the day %q is not a YYYY-MM-DD date", raw))
	}
	today := jobReadNow().UTC().Truncate(24 * time.Hour)
	if day.After(today) || today.Sub(day) > time.Duration(row.DaysBackMax)*24*time.Hour {
		return refuse(fmt.Sprintf("the day %s is outside the %d day(s) back from today (UTC) the row allows", raw, row.DaysBackMax))
	}
	return Decision{Decision: DecisionAllow, Rule: RuleAllowed, Reason: fmt.Sprintf(
		"%s holds the grant for %q: stream %s, day %s", c.Principal, c.Tool, stream, raw)}
}
