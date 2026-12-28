"""`python -m core.cli` — the spelling several callers use, and a package needs this file.

A MODULE IS EXECUTABLE AND A PACKAGE IS NOT. `core/cli.py` could be run with `-m` for free;
`core/cli/` cannot, and the failure is `No module named core.cli.__main__` at the moment a
subprocess starts rather than at import time. That reaches production: `core/cli/childprocs.py`
starts the scheduler daemon this way, and the profile guards' own tests drive
`python -m core.cli <command>` precisely because it is the spelling that does NOT depend on
the console script being installed.

The console script in `pyproject.toml` (`openassist = "core.cli:main"`) and this file are two
doors onto the same function, and both are load-bearing.
"""

import sys

from core.cli.entry import main

if __name__ == "__main__":
    sys.exit(main())
