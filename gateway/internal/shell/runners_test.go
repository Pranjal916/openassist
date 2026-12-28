package shell

import "testing"

// The three ways a script ran with no card in the shipped runner (runners.go), and mawk's `-W exec`: each pauses,
// and the ordinary calls beside them still run.
func TestAScriptHandedOnByARunnerOrAVersionedNamePauses(t *testing.T) {
	for _, line := range []string{
		`python3.13 tidy.py`, `/usr/local/bin/python3.13 x.py`, `python3.13 -c 'import os; os.remove("b")'`, `python2 x.py`, `pypy3 x.py`, `nodejs x.js`,
		`uv run tidy.py`, `uv run python -c 'import os'`, `uv run -m http.server`, `uv run ./x`, `uv run --with rich python x.py`, `uv run --unknown-flag pytest`,
		`uvx ruff check`, `uv tool run ruff`,
		`xargs -I{} sh -c '{}' < list`, `xargs -a list -I{} sh -c '{}'`, `xargs -I % bash -c % < list`, `xargs -i python3 -c {} < list`,
		`awk -W exec prog.awk f`, `awk -Wexec prog.awk f`,
	} {
		if !IsIrreversible(line, nil) {
			t.Errorf("a script ran with no pause: %s", line)
		}
	}
	for _, line := range []string{
		`python3.13 --version`, `uv run pytest`, `uv run --frozen pytest -q`, `uv sync`, `uv pip list`, `xargs -n1 echo < list`, `ls | xargs wc -l`,
		`xargs -I{} cp {} out/ < list`, `awk -W version`, `awk '{print $1}' f`,
	} {
		if IsIrreversible(line, nil) {
			t.Errorf("an ordinary call paused: %s", line)
		}
	}
}
