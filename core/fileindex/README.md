# core.fileindex

What a space that reads folders knows of them: the files in the folders the Files plugin was given, their kinds,
the text of those that are text, and a search over it. Derived (invariant 7): `fileindex.db` is rebuilt from the
plugin. It lives on its own volume that only the console mounts (`core.datadir.fileindex_dir`), never on `state`,
which the agent can write: it holds the text of the owner's files and the owner's exclusions (the one part that is
the owner's). Strictly typed (`tests/architecture/strict_packages.json`).

Nothing walks a disk: the Files plugin's two read tools (`directory_tree`, `read_multiple_files`) go through
`core.plugins.ports.Reads` and the sentinel's decision on every call; SQLite FTS5 holds the index.

- `domain/model.py`: only Markdown and text are read; a PDF, an image or an Office file is listed by name.
- `domain/exclude.py`: shipped never-indexed patterns can be added to and never taken away (keys, `.env`, `.git`,
  `node_modules`, `service-account*.json`, `credentials*`, `*.secret`, a folder named `Private`); the owner's own
  match by name or by path, `*` and `?` only. A matching folder is not entered.
- `domain/parse.py`: the plugin's answers read by shape and bounded; a line that names a secret is left out; a
  listing cut by a bound is a failure, never a shorter list.
- `app/scan.py`: ONE bounded step per idle scheduler tick (`core/jobs/fileindex.py`): list a stale folder, else read
  twenty listed files, else re-read the oldest. A tool that is not a read at Allow is not called.
- `app/search.py`: every word of the question, else any one. No model reads a file for it.

**The wall.** File text is a stranger's: searched, shown as an excerpt through `Shown`, read by no model, never put
in a turn's context. Folders come from the plugin's own settings, so a space cannot widen what a room is given.
`core.fileindex` reaches plugins only through `core.plugins.ports` (`pyproject.toml`). At most 120 KiB of text per
file. Only the console opens it; `tests/deploy/test_compose.py` holds that no other service mounts the volume and
the agent, the rooms and hostd do not name the package.

Tests: `tests/fileindex/`, `tests/api/test_space_files.py`.
