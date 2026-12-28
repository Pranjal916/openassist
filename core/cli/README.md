# core.cli

The command line, one module per command group. `pyproject.toml` names `core.cli:main` (`entry.py`) as the
`openassist` console script; `parser.py` builds the argparse tree.

**The trap:** `core.cli.__init__` re-exports `main`, `build_parser` and every `_cmd_*` handler. Patch the domain
module (`core.cli.<group>`), not this facade, or the test double never reaches the real handler.

- `plugins.py`: `openassist plugins seed` and `install` are clients of the console. They print the install card
  whole, ask y/N, decide it at the one door that accepts, and print no character a terminal would act on. For a
  `registry:` or `package:` source, `--yes` and a non-terminal stdin are refused, since nobody reviewed it. Exit 0
  done, 1 refused, 2 said no. Run it where the bearer is (the console's container).
- `plugins_author.py`: `validate` (`lint`), `pack` and `pin`, offline but for `pin`'s one download. `pack` ships only
  the files the format defines and refuses a dotfile, a secret-shaped name or a link; `validate <tgz>` and `pin`
  hold a tarball to the same net.
- `memory_import.py`: `openassist memory import` refuses prod and takes a tar stream on stdin.
- `childprocs.py`: the processes `openassist serve` owns, spawned and watched from one list.

Tests: `tests/cli/`, plus the tests that drive `core.cli.<group>._cmd_*` directly.
