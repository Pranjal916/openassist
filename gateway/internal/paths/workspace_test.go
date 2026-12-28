package paths

import (
	"path/filepath"
	"testing"
)

// The run's own folder is a root for every namespace, beside the data directory's scratch, and it
// follows the variable the runner reads (core/runner/protocol.py WORKSPACE_ENV).
func TestTheWorkspaceIsARootForEveryNamespace(t *testing.T) {
	t.Setenv("OPENASSIST_DATA_DIR", "/data/x")
	t.Setenv("OPENASSIST_WORKSPACE", "")
	_, roots := NamespaceRoots("work", "/brains/work", nil)
	if !WithinRoots("/workspace/a/b", "/brains/work", roots) || !WithinRoots("/workspace", "/brains/work", roots) {
		t.Errorf("/workspace is not within %v", roots)
	}
	for _, outside := range []string{"/workspace-other/x", "/workspacex", "/workspace/../etc/x", "/etc/x", "/work"} {
		if WithinRoots(outside, "/brains/work", roots) {
			t.Errorf("%q is within %v", outside, roots)
		}
	}

	moved := t.TempDir()
	t.Setenv("OPENASSIST_WORKSPACE", moved)
	_, roots = NamespaceRoots("work", "/brains/work", nil)
	if !WithinRoots(filepath.Join(moved, "x"), "/brains/work", roots) || WithinRoots("/workspace/x", "/brains/work", roots) {
		t.Errorf("the workspace did not follow OPENASSIST_WORKSPACE: %v", roots)
	}
}

// A workspace that is no folder (empty, relative, the filesystem root or a spelling of it) is read as unset: `/` as a root would admit every write.
func TestAWorkspaceThatIsNoFolderIsReadAsUnset(t *testing.T) {
	for _, v := range []string{"", ".", "..", "workspace", "ws/", "/", "//", "/workspace/..", "/workspace/../.."} {
		t.Setenv("OPENASSIST_WORKSPACE", v)
		if got := WorkspaceDir(); got != "/workspace" {
			t.Errorf("OPENASSIST_WORKSPACE=%q gave %q; want /workspace", v, got)
		}
		_, roots := NamespaceRoots("work", "/brains/work", nil)
		if WithinRoots("/etc/x", "/brains/work", roots) || WithinRoots("/opt/homebrew/bin/git", "/brains/work", roots) {
			t.Errorf("OPENASSIST_WORKSPACE=%q admitted a path outside the workspace: %v", v, roots)
		}
	}
}
