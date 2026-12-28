package shell

import "path/filepath"

// RealPath returns the real path a write would land on, following symlinks as far as the filesystem goes. A target usually does not exist
// yet, so it resolves the longest existing ancestor and rejoins the rest; on any error it returns the path it was given. It is the one place
// the gateway touches the disk to place a path: the reader needs it where a spelling below a directory is not a place below it (`cd link`,
// movesOnlyDown), and the policy's containment (`policy.resolveForDecision`) is this walk. TOCTOU is narrowed, not closed: a link planted
// between this answer and the write still wins.
func RealPath(path string) string {
	if path == "" {
		return path
	}
	rest := ""
	cur := filepath.Clean(path)
	// Bounded, because a path is finite and an unbounded loop next to a filesystem is how a decision function becomes a hang.
	for i := 0; i < 64; i++ {
		if real, err := filepath.EvalSymlinks(cur); err == nil {
			if rest == "" {
				return real
			}
			return filepath.Join(real, rest)
		}
		parent := filepath.Dir(cur)
		if parent == cur {
			return path
		}
		rest = filepath.Join(filepath.Base(cur), rest)
		cur = parent
	}
	return path
}
