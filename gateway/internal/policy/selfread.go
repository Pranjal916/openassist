package policy

import (
	v1 "openassist/gateway/api/v1"

	"openassist/gateway/internal/paths"
	"openassist/gateway/internal/shell"
)

// namesOwnCredential reports the gateway's own credential named by this call, if any. It is
// the only enforcement point for this one file: containment refuses `Read(file_path=…/gateway_token)`
// as outside every brain root, but `cat …/gateway_token` names its path inside a shell string,
// and asking what a command reads in general is not answerable. So the question is narrowed to
// whether the call names this gateway's own credential, a short list of exact files. The
// policy file is deliberately not on it: a rail nobody may read is a rail nobody can check,
// and the write side already guards it.
func namesOwnCredential(c ToolCall, p *Policy, fx []v1.Effect) (string, bool) {
	if len(p.Secrets) == 0 {
		return "", false
	}
	if cmd, isShell := commandLine(fx); isShell {
		if named, found := shell.NamesPath(cmd, c.Cwd, p.Secrets); found {
			return named, true
		}
	}
	// And the ordinary tool arms, so the rail does not only know shells. Containment already
	// refuses these, but saying which file was named is a better sentence than "outside your
	// namespace".
	for _, effect := range fx {
		if effect.Path == "" {
			continue
		}
		candidate := paths.AbsClean(effect.Path)
		for _, secret := range p.Secrets {
			if candidate == paths.AbsClean(secret) {
				return candidate, true
			}
		}
	}
	return "", false
}
