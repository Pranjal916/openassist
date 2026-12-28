"""`run_shell` reads a command's pipes as they fill and keeps the first and last of each
(`protocol._Pipe`), so a command that prints a gigabyte costs the runner a mebibyte.
`communicate()` held all of it and cut it after: a 1.2 GB output killed the runner by memory, and
every bash and background command running in it with it.
"""

from __future__ import annotations

import os
import tracemalloc

from core.sandbox.runner import protocol
from core.sandbox.runner.protocol import MAX_OUTPUT_BYTES, capped, run_shell

ENV = {"PATH": os.environ.get("PATH", "/usr/bin:/bin")}
LINE = "x" * 63 + "\n"                                            # 64 bytes, so every kept line is whole or it is not a line of this command


def _run(command: str, tmp_path, timeout_s: float = 60.0):
    return run_shell(command, cwd=tmp_path, env=ENV, timeout_s=timeout_s)


def test_a_huge_output_never_sits_in_memory_whole(tmp_path):
    """128 MiB of output, 128 times what the runner may keep: the peak the call holds stays within a few mebibytes of it."""
    size = 128 * 1024 * 1024
    tracemalloc.start()
    try:
        status, exit_code, raw = _run(f"yes {LINE.strip()} | head -c {size}", tmp_path)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert (status, exit_code) == ("ok", 0)
    assert peak < 16 * 1024 * 1024, f"the call held {peak:,} bytes at its peak for {size:,} bytes of output"
    assert len(raw) <= MAX_OUTPUT_BYTES + 128


def test_a_huge_output_keeps_both_ends_on_a_line_and_counts_what_is_missing(tmp_path):
    """The cut lands between lines (each end is whole lines of the command, none of them half), and the count is every byte that is neither kept nor a cut half line."""
    size = 20 * 1024 * 1024
    _, _, raw = _run(f"yes {LINE.strip()} | head -c {size}", tmp_path)
    text = raw.decode()
    head, marker, tail = text.partition("… ")
    count, _, rest = tail.partition(" bytes from the middle are not kept …\n")
    assert marker and rest, "the line that says what is missing is there"
    kept = len(head) + len(rest)
    assert int(count.replace(",", "")) == size - kept
    assert head and all(line == LINE.strip() for line in head.splitlines()) and head.endswith("\n")
    assert rest and all(line == LINE.strip() for line in rest.splitlines()), "the last end starts at a line too"
    assert capped(raw) == text, "what `run_shell` returns is already the shape `capped` makes, so the second pass leaves it"


def test_stderr_at_the_end_is_what_the_model_reads_last_when_stdout_is_huge(tmp_path):
    """A command prints its failure at the end, and stderr is the end of what is shown whatever stdout did."""
    _, exit_code, raw = _run(f"yes {LINE.strip()} | head -c 30000000; echo 'FAILED: the real error' >&2; exit 3", tmp_path)
    assert exit_code == 3
    assert raw.endswith(b"FAILED: the real error\n") and b"bytes from the middle are not kept" in raw


def test_a_timeout_on_a_command_that_never_stops_printing_returns_bounded_output(tmp_path):
    tracemalloc.start()
    try:
        status, exit_code, raw = _run("yes", tmp_path, timeout_s=1.5)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert (status, exit_code) == ("timeout", None)
    assert peak < 16 * 1024 * 1024 and len(raw) <= MAX_OUTPUT_BYTES + 128
    assert b"bytes from the middle are not kept" in raw


def test_output_that_fits_is_still_kept_whole_and_stdout_comes_before_stderr(tmp_path):
    _, _, raw = _run("echo out; echo err >&2; echo out2", tmp_path)
    assert raw == b"out\nout2\nerr\n"
    size = MAX_OUTPUT_BYTES - 1
    _, _, whole = _run(f"head -c {size} /dev/zero | tr '\\0' 'a'", tmp_path)
    assert whole == b"a" * size, "a stream within the cap is not cut"


def test_the_pipes_are_closed_after_every_command(tmp_path, monkeypatch):
    """A runner serves for days: a pipe left open per command is a file descriptor lost per command."""
    made = []
    real = protocol.subprocess.Popen

    def watch(*args, **kwargs):
        made.append(real(*args, **kwargs))
        return made[-1]

    monkeypatch.setattr(protocol.subprocess, "Popen", watch)
    _run("echo hi", tmp_path)
    _run("sleep 30", tmp_path, timeout_s=0.5)
    assert len(made) == 2 and all(proc.stdout.closed and proc.stderr.closed for proc in made)
