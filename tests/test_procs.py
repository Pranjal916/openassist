"""`tests.procs.gone` answers the same on Linux and macOS: a marker nothing runs is gone (not matched by the shell that asked), a live process is not, a killed one is."""

from __future__ import annotations

import os
import signal
import subprocess

from tests.procs import gone


def test_a_marker_nothing_runs_is_gone_and_is_not_found_in_the_question_asking_it():
    assert gone(f"sleep 79.{os.getpid()}", within_s=0.5)


def test_a_running_process_is_not_gone_until_it_is_killed():
    marker = f"sleep 78.{os.getpid()}"
    proc = subprocess.Popen(["sleep", marker.split()[1]], start_new_session=True)
    try:
        assert not gone(marker, within_s=0.3)
        os.killpg(proc.pid, signal.SIGKILL)
        proc.wait(timeout=5)
        assert gone(marker, within_s=3.0)
    finally:
        if proc.poll() is None:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.wait(timeout=5)


def test_a_process_whose_command_only_begins_with_the_marker_is_not_the_marker():
    """A pid is the front of other pids: `sleep 77.123` is inside `sleep 77.1230`, which a check running beside this one on a shared host may have in flight."""
    proc = subprocess.Popen(["sleep", f"77.{os.getpid()}0"], start_new_session=True)
    try:
        assert gone(f"sleep 77.{os.getpid()}", within_s=0.3)
    finally:
        os.killpg(proc.pid, signal.SIGKILL)
        proc.wait(timeout=5)


def test_a_marker_inside_a_shell_line_is_still_found_with_a_separator_after_it():
    marker = f"sleep 76.{os.getpid()}"
    proc = subprocess.Popen(["sh", "-c", f"{marker} & {marker}; echo never"], start_new_session=True)
    try:
        assert not gone(marker, within_s=0.3)
    finally:
        os.killpg(proc.pid, signal.SIGKILL)
        proc.wait(timeout=5)
