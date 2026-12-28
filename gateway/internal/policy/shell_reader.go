package policy

import (
	"fmt"

	"openassist/gateway/internal/digest"
	"openassist/gateway/internal/shell"
)

// THE STRICT SHELL READER'S ROLLOUT (docs/specs/shell-allowlist.md, "What ships today: shadow"). The reader in internal/shell/strict.go says whether every program, option and word of a command line was read. In
// `shadow` it runs beside today's decision and only writes its answer on the audit row (`strict`, `strict_reason`): the decision, its rule and its reason are what they were without it,
// which is how the shadow rows are compared before anything is asked of it. `enforce` is not built, and the loader refuses it, so a typo cannot turn a half-built rail on.
const (
	ShellReaderOff    = "off"
	ShellReaderShadow = "shadow"
)

func (p *Policy) validateShellReader() error {
	switch p.ShellReader {
	case "", ShellReaderOff, ShellReaderShadow:
		return nil
	}
	return fmt.Errorf("shell_reader must be %q or %q (there is no enforce yet), got %q", ShellReaderOff, ShellReaderShadow, p.ShellReader)
}

// strictShadow is the strict reader's answer to a shell call's command line, for the audit row: its class (`pass`, `ask`, `bounce`) and the reason it paused, or nothing for a call that runs
// no command or while the key is off. The reason's label is a name the line chose: the reader keeps only names (strict_opts.go, labelFits), and what the digest would redact is `other`.
func (p *Policy) strictShadow(r *request) (class, reason string) {
	if p.ShellReader != ShellReaderShadow {
		return "", ""
	}
	cmd, ok := commandLine(r.effects)
	if !ok {
		return "", ""
	}
	v := shell.ReadStrictInChild(cmd)
	id := v.ID()
	if digest.HasSecretShape(id) {
		id = v.Reason + ":other" // the reader's own label check has no list of providers' key prefixes; the digest has
	}
	return v.Class(), id
}
