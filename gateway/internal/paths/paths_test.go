package paths

import (
	"testing"
)

// TestExtractPath mirrors TestExtractHost's shape (egress_test.go) for the
// analogous path extraction function.
func TestExtractPath(t *testing.T) {
	cases := []struct {
		name      string
		input     map[string]any
		wantPath  string
		wantFound bool
	}{
		{"path key", map[string]any{"path": "notes/x.md"}, "notes/x.md", true},
		{"file_path key", map[string]any{"file_path": "/a/b.md"}, "/a/b.md", true},
		{"filePath key", map[string]any{"filePath": "/a/b.md"}, "/a/b.md", true},
		{"target key", map[string]any{"target": "/a/b.md"}, "/a/b.md", true},
		{"path takes priority over file_path", map[string]any{"path": "p", "file_path": "f"}, "p", true},
		{"missing keys entirely", map[string]any{"other": "thing"}, "", false},
		{"non-string path value falls through to next key", map[string]any{"path": 42, "target": "/a/b.md"}, "/a/b.md", true},
		{"non-string value and no other key: not found", map[string]any{"path": 42}, "", false},
		{"empty string value skipped", map[string]any{"path": ""}, "", false},
		{"nil input map", map[string]any(nil), "", false},
	}

	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			path, found := Extract(tc.input)
			if found != tc.wantFound {
				t.Fatalf("found = %v, want %v (path=%q)", found, tc.wantFound, path)
			}
			if found && path != tc.wantPath {
				t.Errorf("path = %q, want %q", path, tc.wantPath)
			}
		})
	}
}

// TestPathWithinRoots exercises the containment helper directly, in particular the
// sibling-prefix trap that a naive strings.HasPrefix would get wrong.
func TestPathWithinRoots(t *testing.T) {
	brainRoot := "/x/health"
	roots := []string{brainRoot, "/scratch"}

	cases := []struct {
		name      string
		candidate string
		want      bool
	}{
		{"relative resolves against brain root, inside", "notes/a.md", true},
		{"relative escapes via traversal", "../outside.md", false},
		{"absolute equal to root", "/x/health", true},
		{"absolute inside root", "/x/health/notes/a.md", true},
		{"sibling directory sharing a string prefix is NOT inside", "/x/health-secrets/n.md", false},
		{"absolute inside second root (scratch)", "/scratch/run-1/out.json", true},
		{"absolute outside everything", "/etc/passwd", false},
		{"NUL byte rejected", "notes/bad\x00.md", false},
	}

	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			got := WithinRoots(tc.candidate, brainRoot, roots)
			if got != tc.want {
				t.Errorf("WithinRoots(%q, %q, %v) = %v, want %v", tc.candidate, brainRoot, roots, got, tc.want)
			}
		})
	}
}

// The two senses of containment, held apart. WithinRoots is read where true means ALLOWED,
// so folding there would widen a grant on a case-sensitive volume; TouchesRoots is read
// where true means STOPPED, so folding there only ever stops more. A single folded helper
// used for both would have fixed the brain-write rail and broken the containment rule in
// the same commit.
func TestTouchesRootsFoldsCaseAndWithinRootsDoesNot(t *testing.T) {
	brainRoot := "/x/health"
	roots := []string{brainRoot, "/scratch"}

	shifted := "/x/Health/notes/a.md"
	if WithinRoots(shifted, brainRoot, roots) {
		t.Error("WithinRoots folded case -- the containment rule would admit a path " +
			"outside the grant on a case-sensitive volume")
	}
	if !TouchesRoots(shifted, brainRoot, roots) {
		t.Error("TouchesRoots missed a spelling that opens a file inside the brain")
	}

	// Folding must not reach past the segment boundary the sibling-prefix trap guards.
	if TouchesRoots("/x/Health-secrets/n.md", brainRoot, roots) {
		t.Error("folding turned a sibling directory into a brain write")
	}
	if TouchesRoots("/etc/passwd", brainRoot, roots) {
		t.Error("folding admitted a path outside every root")
	}
}
