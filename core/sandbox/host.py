"""The host driver (dev only): `bash` runs on this process's host with the runner's named environment.
Chosen only by `OPENASSIST_SANDBOX_DRIVER=host`, refused inside a container. No isolation and no ticket:
there is no runner here to verify one."""

from __future__ import annotations

from pathlib import Path

from core.sandbox.runner.protocol import Snapshots, cancel, capped, named_env, run_shell
from core.sandbox.runner.unpack import unpack
from core.sandbox.contract import OnOutput, SandboxResult, Unpacked

__all__ = ["HostSandbox"]


class HostSandbox:
    name = "host"

    def run(self, command: str, *, cwd: str | Path, timeout_s: float, trace_id: str,
            ticket: str = "", on_output: OnOutput | None = None) -> SandboxResult:
        Path(cwd).mkdir(parents=True, exist_ok=True)
        try:
            # Unlocked: with no ticket this lane cannot tell an approved command from an unseen one, and a
            # lock would refuse an approved `source .venv/bin/activate`. Dev only; the gateway's reading of
            # the line is its wall.
            status, exit_code, raw = run_shell(command, cwd=cwd, env=named_env(trace_id),
                                               timeout_s=timeout_s, locked=False, trace_id=trace_id,
                                               on_output=Snapshots(on_output) if on_output else None)
        except OSError as exc:
            return SandboxResult(None, f"could not run: {exc}", "exception", isolated=False)
        if status == "timeout":
            return SandboxResult(None, capped(raw), "timeout", isolated=False)
        return SandboxResult(exit_code, capped(raw) or "(no output)", "ok", isolated=False)

    def boot_id(self, *, refresh: bool = False, trace_id: str = "") -> str:
        return ""

    def cancel(self, trace_id: str) -> int:
        return cancel(trace_id)

    def put(self, path: str | Path, data: bytes, *, trace_id: str = "", offset: int = 0, drop: bool = False) -> str:
        target = Path(path)
        try:
            if drop:
                target.unlink(missing_ok=True)
                return ""
            target.parent.mkdir(parents=True, exist_ok=True)
            if offset and (not target.exists() or target.stat().st_size != offset):
                return f"the file is not {offset} bytes long, so this piece does not follow it"
            with target.open("ab" if offset else "wb") as out:
                out.write(data)
        except OSError as exc:
            return f"{type(exc).__name__}: {exc}"
        return ""

    def unpack(self, path: str | Path, *, trace_id: str = "", name: str = "", keep: bool = False) -> Unpacked:
        # The host lane has no workspace root of its own: the archive's run folder (the parent of its `sources/`) is the root.
        return unpack(Path(path), Path(path).parent.parent, name=name, keep=keep)
