package policy

import "testing"

// The shipped mapping, not a hand-built scope: the curation job runs under `curate`, which admits no
// shell and no memory write, and a chat spawn limited to `memory-read` is admitted its three read
// tools and refused everything that writes, fetches, spawns or runs a command.
func TestTheShippedCurateAndMemoryReadScopesAdmitTheirToolsAndRefuseTheRest(t *testing.T) {
	p, err := LoadPolicy(shippedPolicyPath)
	if err != nil {
		t.Fatalf("cannot load the shipped policy: %v", err)
	}
	if got := p.Jobs["curate"].Scope; got != "curate" {
		t.Fatalf("the curation job runs under scope %q, want curate", got)
	}
	for _, tool := range []string{"bash", "Bash", "web_fetch", "memory_write"} {
		if p.ScopeRefusal("curate", tool) == "" {
			t.Errorf("curate admits %q", tool)
		}
	}
	for _, tool := range []string{"memory_search", "memory_read", "recall_output"} {
		if r := p.ScopeRefusal("memory-read", tool); r != "" {
			t.Errorf("memory-read refuses %q: %s", tool, r)
		}
	}
	for _, tool := range []string{"memory_write", "memory_edit_head", "web_fetch", "web_search", "spawn", "bash"} {
		if p.ScopeRefusal("memory-read", tool) == "" {
			t.Errorf("memory-read admits %q", tool)
		}
	}
}

// A job's scope is the whole of what it may call, so a shell reaches no job unless a scope lists one. Every job
// in the shipped table names a scope the policy defines (an empty scope admits everything, an undefined one is
// refused for being undefined and not for its list) and that scope refuses both spellings of a shell.
func TestEveryShippedJobsScopeRefusesBash(t *testing.T) {
	p, err := LoadPolicy(shippedPolicyPath)
	if err != nil {
		t.Fatalf("cannot load the shipped policy: %v", err)
	}
	if len(p.Jobs) == 0 {
		t.Fatal("the shipped policy lists no jobs")
	}
	for name, job := range p.Jobs {
		if _, ok := p.Scopes[job.Scope]; !ok {
			t.Errorf("job %q runs under scope %q, which the shipped policy does not define", name, job.Scope)
			continue
		}
		for _, tool := range []string{"bash", "Bash"} {
			if p.ScopeRefusal(job.Scope, tool) == "" {
				t.Errorf("job %q: scope %q admits %q", name, job.Scope, tool)
			}
		}
	}
}

// The shipped plugin-install job: its scope lists the room start (which the server decides before the rule chain, so no allow
// list names it) and its read of the plugin registry (a job's own call, on no allow list), and nothing in the allow list, it names no parent, and no other job shares its scope.
func TestTheShippedPluginInstallJobAdmitsARoomStartAndRefusesEveryOtherTool(t *testing.T) {
	p, err := LoadPolicy(shippedPolicyPath)
	if err != nil {
		t.Fatalf("cannot load the shipped policy: %v", err)
	}
	job, ok := p.Jobs["plugin-install"]
	if !ok || !job.RootOnly || job.Scope != "room-start" {
		t.Fatalf("the plugin-install job is %+v (present %v), want a root-only job under room-start", job, ok)
	}
	if why := p.ScopeRefusal(job.Scope, RoomStartTool); why != "" {
		t.Errorf("the install's scope refuses a room start: %s", why)
	}
	if why := p.ScopeRefusal(job.Scope, "registry_get"); why != "" {
		t.Errorf("the install's scope refuses its read of the registry: %s", why)
	}
	for _, tool := range append([]string{"bash", "Bash", "mcp__widgets__create_issue"}, p.Allow...) {
		if p.ScopeRefusal(job.Scope, tool) == "" {
			t.Errorf("the install's scope admits %q", tool)
		}
	}
	for name, other := range p.Jobs {
		if name != "plugin-install" && other.Scope == job.Scope {
			t.Errorf("job %q shares the install's scope", name)
		}
	}
	if contains(p.Allow, RoomStartTool) {
		t.Errorf("the allow list names %s, which no rule reads", RoomStartTool)
	}
}
