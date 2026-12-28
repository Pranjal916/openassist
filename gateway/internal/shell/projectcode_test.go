package shell

import "testing"

// a pip install counts as wheel-only, and so runs no fetched code, only when it refuses every sdist and names each
// package by a bare `name[==version]` or a `.whl`. Any other operand or option may build a stranger's code, which asks.
func TestAPipInstallIsWheelOnlyOnlyWhenEveryWordIsKnown(t *testing.T) {
	const wheels = "--offline --no-index --find-links sources --only-binary :all: "
	for _, line := range []string{
		"pip install " + wheels + "pytest",
		"uv pip install " + wheels + "pytest==8.3.3 iniconfig",
		"uv pip install --offline --no-index --find-links=/workspace/sources --only-binary=:all: requests[socks]",
		"python -m pip install -q " + wheels + "pytest",
		"pip install --no-index --only-binary :all: sources/pytest-8.3.3-py3-none-any.whl",
		"uv pip install --python 3.12 " + wheels + "pytest",
		"uv pip install -p cpython3.12 " + wheels + "pytest",
		"uv --python 3.12 pip install " + wheels + "pytest",
		"uv --cache-dir c pip install " + wheels + "pytest",
		"pip install --only-binary :all: --target out -U --no-deps pytest",
	} {
		if program, runs := RunsWorkspaceCode(line); runs {
			t.Errorf("a wheel-only install read as running the workspace's code (%s): %s", program, line)
		}
	}
	for _, line := range []string{
		// a bare name with no refusal of sdists may resolve to a fetched repo's `<repo>-<version>.tar.gz` in a find-links folder
		"pip install --no-index --find-links sources foo",
		"uv pip install --offline --no-index --find-links sources foo",
		// VCS and file URLs, direct references
		"pip install " + wheels + "git+https://example.com/o/r.git",
		"pip install " + wheels + "git+ssh://git@example.com/o/r.git",
		"pip install " + wheels + "hg+https://example.com/r",
		"pip install " + wheels + "file:///workspace/r",
		"pip install " + wheels + "file:///workspace/x-1.0-py3-none-any.whl",
		"pip install " + wheels + "'foo @ file:///workspace/r'",
		"pip install " + wheels + "foo@file:///workspace/r",
		// local paths
		"pip install " + wheels + ".",
		"pip install " + wheels + "./r",
		"pip install " + wheels + "../r",
		"pip install " + wheels + "/workspace/r",
		"pip install " + wheels + "sources/r",
		"python -m pip install " + wheels + "/workspace/sources/r",
		// sdists of every suffix
		"pip install " + wheels + "r-1.0.tar.gz",
		"pip install " + wheels + "r-1.0.tar.bz2",
		"pip install " + wheels + "r-1.0.tar.xz",
		"pip install " + wheels + "r-1.0.zip",
		"pip install " + wheels + "r-1.0.tgz",
		"pip install " + wheels + "r-1.0.tar",
		"pip install " + wheels + "r-1.0.tar.lzma", // pip's ARCHIVE_EXTENSIONS, every one
		"pip install " + wheels + "r-1.0.tbz",
		"pip install " + wheels + "r-1.0.txz",
		"pip install " + wheels + "r-1.0.tlz",
		"pip install " + wheels + "r-1.0.tar.lz",
		// options that build, and options this reader does not know
		"pip install --no-index --find-links sources --only-binary=:none: foo",
		"pip install " + wheels + "--only-binary :none: foo",
		"pip install " + wheels + "--no-binary :all: foo",
		"pip install " + wheels + "--no-binary=foo foo",
		"pip install " + wheels + "-e .",
		"pip install " + wheels + "--editable=./r",
		"pip install " + wheels + "-r requirements.txt",
		"pip install " + wheels + "--requirement=req.txt",
		"pip install " + wheels + "--some-new-option foo",
		"pip install " + wheels + "'foo>=1'",
		"uv pip install " + wheels + "-e .",
		"pip install --no-index sources/pytest-8.3.3-py3-none-any.whl", // its dependencies may resolve to an sdist
		"uv pip install --python .venv/bin/python " + wheels + "pytest",
		"uv pip install --python=/workspace/r/python " + wheels + "pytest",
		// a venv root by name, a uv global option before `pip`, a constraints file (pip honours a direct reference in one)
		"uv pip install --python .venv " + wheels + "pytest",
		"uv pip install -p venv " + wheels + "pytest",
		"uv pip install --python=python " + wheels + "pytest",
		"uv --python .venv pip install " + wheels + "pytest",
		"uv -p .venv pip install " + wheels + "pytest",
		"uv --directory sub pip install " + wheels + "pytest",
		"uv --project sub pip install " + wheels + "pytest",
		"uv --config-file c.toml pip install " + wheels + "pytest",
		"uv --some-new-global x pip install " + wheels + "pytest",
		"pip install " + wheels + "-c c.txt foo",
		"pip install " + wheels + "--constraint=c.txt foo",
		"uv pip install " + wheels + "-c c.txt foo",
	} {
		if _, runs := RunsWorkspaceCode(line); !runs {
			t.Errorf("an install that may build read as wheel-only: %s", line)
		}
	}
}
