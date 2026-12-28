# core.runner

The runner (`runner`), the hands in `docs/security.md`'s three zones: where `bash` runs. A unix socket with
no bearer, no mount and no network (`docs/specs/3-gateway.md`). The sentinel decides whether a command may run;
this package decides where an allowed one executes and (L2) verifies the decision is the one the sentinel signed.

- `protocol.py`: the one JSON shape, and the named child environment (`PATH`, `HOME`, `LANG`, `TERM`,
  `OPENASSIST_RUN_TRACE`, `USER_CONFIG`). `HOME` is the run's own (`<workspace>/.homes/<digest>`, 0700) and every
  tool's user-wide settings file is `/dev/null`, so a `.gitconfig` one run writes never runs in another (every
  run is still one uid). `sweep` kills and reaps every process no running command owns, at each command's end and
  every `SWEEP_EVERY_S`: the runner is PID 1, so a `setsid` daemon dies with its command. `WATCHED_ENV` (the
  names that pick the code a program runs: `PATH`, `BASH_ENV`, `LD_PRELOAD`, …) is read-only in its shell (bash, as the gateway reads the line) before
  the first word; assigning one fails unless the ticket says a human tapped that exact command (`approved`). It
  holds for the line only. `tests/runner/test_protocol.py` keeps the list in step with the gateway's
  `dangerousEnvVars`. `GIT_FORCED` pins the git settings a repository's config cannot change (no fsmonitor, hook, signature check
  or bare-repository discovery; `cat` as pager), and `gitbin/git` sets every per-driver program key (filters,
  textconv, diff and merge drivers, trailers, pagers) empty and adds `--no-ext-diff --no-textconv`, so a card-free
  read runs no program a repository names.
- `ticket.py`: `BOOT_ID` (minted once at import) and `verify()`, which checks a signed ticket against the exact
  call and `BOOT_ID` with `OPENASSIST_EXEC_PUBLIC_KEY`. Pure, and no import of `core.security`: `core.runner` is
  the bottom layer (`pyproject.toml`).
- `server.py`: `openassist runner` on `OPENASSIST_RUNNER_SOCKET`, one connection per command, refusing anything
  `ticket.verify` does not pass before the cwd is created.
- `unpack.py`: a tarball `fetch_source` saved, unpacked into a fresh folder with no link, path out, device, setuid
  bit or git settings (`tarfile.data_filter`, links made last), so the model never needs `tar xzf`
  (`tests/runner/test_unpack.py`).
- `client.py`: `run()`, or `runner_unavailable` when the socket cannot be reached.

`core.agent.toolbox._bash` is the only caller. With no socket it runs locally only when
`OPENASSIST_SANDBOX_DRIVER=host` (dev only, refused in a container); any other driver answers `runner_unavailable`.
**The host lane carries no ticket.**

- **Output is bounded as it is read**: the first and last half of `MAX_OUTPUT_BYTES` per pipe, cut on a line
  (`tests/runner/test_streamed_output.py`).
- **Live progress is opt-in** (`"stream": true`, `protocol.Snapshots`); without it the reply is byte-identical
  (`tests/runner/test_live_progress.py`).
- **Reap bound**: after a timeout kill, `OPENASSIST_RUNNER_REAP_SECONDS` (default 5) for the pipes to close; an
  unusable value refuses at start. A failed read kills the process group before the error reaches the caller.

Tests: `tests/runner/`; the ticket's lockstep with `gateway/internal/exectoken` is
`tests/contract/test_exec_ticket_lockstep.py`.
