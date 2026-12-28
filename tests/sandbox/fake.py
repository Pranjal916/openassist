"""A `Sandbox` double for tests: runs nothing and returns whatever it is scripted with (including `isolated`)."""

from __future__ import annotations

from pathlib import Path

from core.sandbox.contract import SandboxResult, Unpacked

__all__ = ["FakeSandbox"]


class FakeSandbox:
    name = "fake"

    def __init__(self, reply: SandboxResult | None = None, boot: str = "fake-boot",
                 progress: list[tuple[bytes, int, int]] | None = None) -> None:
        self.reply = reply or SandboxResult(0, "ok", "ok", nonce="fake-nonce")
        #: Snapshots handed to a caller's `on_output` before the reply, as the runner would stream them.
        self.progress = list(progress or [])
        self.boot = boot
        self.calls: list[dict] = []
        self.boot_asks: list[dict] = []

    def run(self, command: str, *, cwd: str | Path, timeout_s: float, trace_id: str,
            ticket: str = "", on_output=None) -> SandboxResult:
        self.calls.append({"command": command, "cwd": str(cwd), "timeout_s": timeout_s,
                           "trace_id": trace_id, "ticket": ticket})
        for snapshot in self.progress if on_output else ():
            on_output(*snapshot)
        return self.reply

    def boot_id(self, *, refresh: bool = False, trace_id: str = "") -> str:
        self.boot_asks.append({"refresh": refresh, "trace_id": trace_id})
        return self.boot

    def cancel(self, trace_id: str) -> int:
        self.cancelled = [*getattr(self, "cancelled", []), trace_id]
        return 0

    def put(self, path: str | Path, data: bytes, *, trace_id: str = "", offset: int = 0, drop: bool = False) -> str:
        self.puts = [*getattr(self, "puts", []), (str(path), len(data))]
        return ""

    def unpack(self, path: str | Path, *, trace_id: str = "", name: str = "", keep: bool = False) -> Unpacked:
        self.unpacks = [*getattr(self, "unpacks", []), str(path)]
        return Unpacked(error="the fake sandbox unpacks nothing")
