"""The compose driver: today's runner socket, and no claim of isolation.

The runner holds no bearer, no mount and no network, but it shares the image's kernel and
uid with the agent, so every result says `isolated=False`.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from core.sandbox.runner import client as runner_client
from core.sandbox.contract import OnOutput, SandboxResult, Unpacked

__all__ = ["ComposeSandbox"]


class ComposeSandbox:
    name = "compose"

    def run(self, command: str, *, cwd: str | Path, timeout_s: float, trace_id: str,
            ticket: str = "", on_output: OnOutput | None = None) -> SandboxResult:
        got = runner_client.run(command, cwd=cwd, timeout_s=timeout_s, trace_id=trace_id,
                                ticket=ticket, on_output=on_output)
        return self._stamp(SandboxResult(got.exit, got.output, got.status, reason=got.reason,
                                         nonce=got.nonce, isolated=False))

    def boot_id(self, *, refresh: bool = False, trace_id: str = "") -> str:
        return runner_client.boot_id(refresh=refresh)

    def cancel(self, trace_id: str) -> int:
        return runner_client.cancel(trace_id)

    def put(self, path: str | Path, data: bytes, *, trace_id: str = "", offset: int = 0, drop: bool = False) -> str:
        return runner_client.put(str(path), data, trace_id=trace_id, offset=offset, drop=drop)

    def unpack(self, path: str | Path, *, trace_id: str = "", name: str = "", keep: bool = False) -> Unpacked:
        return runner_client.unpack(str(path), trace_id=trace_id, name=name, keep=keep)

    @staticmethod
    def _stamp(result: SandboxResult) -> SandboxResult:
        """The one place a compose result is finished: it may never claim isolation."""
        if result.isolated is not False:
            raise RuntimeError("the compose driver cannot claim isolation")
        return replace(result, isolated=False)
