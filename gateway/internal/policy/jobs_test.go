package policy

import (
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"testing"
	"time"

	"openassist/gateway/internal/attacks"
)

// loadWithBlocks loads a minimal policy with the given raw extra top-level members.
func loadWithBlocks(t *testing.T, extra string) (*Policy, error) {
	t.Helper()
	dir := t.TempDir()
	path := filepath.Join(dir, "policy.json")
	body := `{"version":6,"max_live_caller_keys":64,"per_caller_queue_depth":4,"max_subagent_depth":1,
	  "max_subagent_slots":2,"agent":{},"max_action_len":16384,"run_grant_ttl_secs":1200,"allow":["Read","memory_read"],
	  "egress_allowlist":["vendor.example.com"],"namespaces":{"work":{}}` + extra + `}`
	if err := os.WriteFile(path, []byte(body), 0o600); err != nil {
		t.Fatal(err)
	}
	return LoadPolicy(path)
}

const mailScope = `"scopes":{"mail-read":{"tools":["memory_read"]}}`

// A JOB MANIFEST NAMING AN UNDEFINED SCOPE, A NON-POSITIVE TTL OR A NAME THAT CANNOT BE A PRINCIPAL
// REFUSES TO LOAD, naming the key. Controls: the same file with the manifest fixed loads and mints,
// an unknown job mints nothing, and a policy with no jobs block still loads (the upgrade case).
func TestAJobManifestIsValidatedAtLoad(t *testing.T) {
	holds := true
	p, err := loadWithBlocks(t, `,`+mailScope+`,"jobs":{"mail":{"scope":"mail-read","ttl_secs_max":600}}`)
	if err != nil {
		t.Fatalf("a valid manifest was refused: %v", err)
	}
	principal, scope, ttl, ok := p.MintJob("mail")
	if !ok || principal != "job:mail" || scope != "mail-read" || ttl != 600*time.Second {
		t.Errorf("MintJob(mail) = %q %q %v %v", principal, scope, ttl, ok)
		holds = false
	}
	if _, _, _, ok := p.MintJob("backup"); ok {
		t.Error("an undeclared job was minted")
		holds = false
	}
	if p, err := loadWithBlocks(t, ""); err != nil || len(p.Jobs) != 0 {
		t.Errorf("a policy with no jobs block: %v %v", p, err)
		holds = false
	}
	for name, test := range map[string]struct{ jobs, key string }{
		"an undefined scope": {`{"mail":{"scope":"ghost","ttl_secs_max":60}}`, "jobs.mail.scope"},
		"no scope":           {`{"mail":{"ttl_secs_max":60}}`, "jobs.mail.scope"},
		"a zero ttl":         {`{"mail":{"scope":"mail-read","ttl_secs_max":0}}`, "jobs.mail.ttl_secs_max"},
		"no ttl":             {`{"mail":{"scope":"mail-read"}}`, "jobs.mail.ttl_secs_max"},
		"a negative ttl":     {`{"mail":{"scope":"mail-read","ttl_secs_max":-5}}`, "jobs.mail.ttl_secs_max"},
		"a colon in a name":  {`{"a:b":{"scope":"mail-read","ttl_secs_max":60}}`, "a:b"},
		"an upper-case name": {`{"Mail":{"scope":"mail-read","ttl_secs_max":60}}`, "Mail"},
		"an unknown key":     {`{"mail":{"scope":"mail-read","ttl_secs_max":60,"ttl":9}}`, "ttl"},
	} {
		_, err := loadWithBlocks(t, `,`+mailScope+`,"jobs":`+test.jobs)
		if err == nil || !strings.Contains(err.Error(), test.key) {
			t.Errorf("%s: err = %v, want a refusal naming %q", name, err, test.key)
			holds = false
		}
	}
	if _, err := loadWithBlocks(t, `,"jobs":{"mail":{"scope":"mail-read","ttl_secs_max":60}}`); err == nil {
		t.Error("a job under a policy that defines no scopes loaded")
		holds = false
	}
	for name, test := range map[string]string{
		"a job ttl of a century": `{"mail":{"scope":"mail-read","ttl_secs_max":3153600000}}`,
		"a job ttl past a day":   `{"mail":{"scope":"mail-read","ttl_secs_max":86401}}`,
	} {
		if _, err := loadWithBlocks(t, `,`+mailScope+`,"jobs":`+test); err == nil || !strings.Contains(err.Error(), "ttl_secs_max") {
			t.Errorf("%s: err = %v", name, err)
			holds = false
		}
	}
	if _, err := loadWithBlocks(t, `,`+mailScope+`,"jobs":{"mail":{"scope":"mail-read","ttl_secs_max":86400}}`); err != nil {
		t.Errorf("a job ttl of exactly a day was refused: %v", err)
		holds = false
	}
	attacks.Check(t, "idn-09", holds)
}

// turn_ttl_secs_max, when present, is from 1 to a day: zero, negative and huge refuse; absent loads.
func TestTheTurnTTLCeilingIsValidatedWhenPresent(t *testing.T) {
	for _, bad := range []string{"0", "-1", "86401", "9223372036854775807"} {
		if _, err := loadWithBlocks(t, `,"turn_ttl_secs_max":`+bad); err == nil || !strings.Contains(err.Error(), "turn_ttl_secs_max") {
			t.Errorf("turn_ttl_secs_max %s: err = %v", bad, err)
		}
	}
	if p, err := loadWithBlocks(t, `,"turn_ttl_secs_max":86400`); err != nil || p.TurnTTLMax() != 86400*time.Second {
		t.Errorf("a ceiling of a day: %v %v", p, err)
	}
	if p, err := loadWithBlocks(t, ""); err != nil || p.TurnTTLMax() != DefaultTurnTTLSecsMax*time.Second {
		t.Errorf("absent: %v %v", p, err)
	}
}

// BOTH AUDIT BOUNDS HAVE A CEILING AND AN UPPER BOUND IS REFUSED AT LOAD, naming the key; the values at
// the ceiling load, and one past it does not. The three reserved keys are checked by the same function.
func TestTheAuditBoundsHaveACeilingAndTheReservedKeysAreCheckedAtLoad(t *testing.T) {
	load := func(keys, depth int) error {
		dir := t.TempDir()
		path := filepath.Join(dir, "policy.json")
		body := strings.NewReplacer("\"max_live_caller_keys\":64", "\"max_live_caller_keys\":"+strconv.Itoa(keys),
			"\"per_caller_queue_depth\":4", "\"per_caller_queue_depth\":"+strconv.Itoa(depth)).Replace(
			`{"version":6,"max_live_caller_keys":64,"per_caller_queue_depth":4,"max_subagent_depth":1,
	  "max_subagent_slots":2,"agent":{},"max_action_len":16384,"run_grant_ttl_secs":1200,"allow":["Read"],"namespaces":{"work":{}}}`)
		if err := os.WriteFile(path, []byte(body), 0o600); err != nil {
			t.Fatal(err)
		}
		_, err := LoadPolicy(path)
		return err
	}
	for name, test := range map[string]struct {
		keys, depth int
		key         string
	}{
		"keys past the ceiling":   {MaxLiveCallerKeysCeiling + 1, 4, "max_live_caller_keys"},
		"depth past the ceiling":  {64, PerCallerQueueDepthCeiling + 1, "per_caller_queue_depth"},
		"keys a billion":          {1_000_000_000, 4, "max_live_caller_keys"},
		"keys under the reserved": {BaseReservedKeys, 4, "max_live_caller_keys"},
	} {
		if err := load(test.keys, test.depth); err == nil || !strings.Contains(err.Error(), test.key) {
			t.Errorf("%s: err = %v, want a refusal naming %q", name, err, test.key)
		}
	}
	if err := load(MaxLiveCallerKeysCeiling, PerCallerQueueDepthCeiling); err != nil {
		t.Errorf("values at the ceilings were refused: %v", err)
	}
	if err := load(BaseReservedKeys+1, 1); err != nil {
		t.Errorf("one key over the reserved three was refused: %v", err)
	}
}

// The shipped policy declares no job for the retired mail and calendar sync, and no scope that admits the
// retired connector_api: a job that names either would mint a principal for work nothing runs.
func TestTheShippedPolicyDeclaresNoSyncJobOrScope(t *testing.T) {
	p, err := LoadPolicy(filepath.Join("..", "..", "..", "config", "policy.json"))
	if err != nil {
		t.Fatal(err)
	}
	for _, job := range []string{"mail", "calendar"} {
		if _, _, _, ok := p.MintJob(job); ok {
			t.Errorf("the shipped policy still declares the %s job", job)
		}
	}
	for name, scope := range p.Scopes {
		if contains(scope.Tools, "connector_api") {
			t.Errorf("scope %s admits connector_api: nothing performs it any more", name)
		}
	}
}
