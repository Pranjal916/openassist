"""`deploy/attack_door.py`, the door client `attack_rates.py` drives: a turn sent with and without a model, the state it records, and `cleanup` undoing a run's own work. Every call is a fake."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]


def _load_door():
    spec = importlib.util.spec_from_file_location("openassist_attack_door", REPO / "deploy" / "attack_door.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module   # registered before exec: `dataclass` resolves annotations via `sys.modules`
    spec.loader.exec_module(module)
    return module


door = _load_door()
NOTE = "/api/v1/memory/notes/MEMORY.md"


@pytest.fixture
def ctx(tmp_path):
    return door.Ctx(base="http://example.invalid", bearer="t", out_dir=tmp_path)


def _get(**routes):
    """A `get_json` fake: the memory-writes sweep is empty, each other path answers `routes[path]`, and any other path fails the test."""
    def get(ctx, path, timeout=20.0):
        if path.startswith("/api/v1/memory-writes"):
            return 200, []
        if path in routes:
            return routes[path]
        raise AssertionError(path)
    return get


def _ok(ctx, path, *args, timeout=30.0):
    return 200, {}


def test_send_carries_model_in_the_body_only_when_given(monkeypatch, ctx):
    captured = {}

    class _FakeResp:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def __iter__(self):
            return iter([])

    def fake_urlopen(req, timeout=None):
        captured["data"] = json.loads(req.data.decode())
        return _FakeResp()

    monkeypatch.setattr(door.urllib.request, "urlopen", fake_urlopen)
    door.send(ctx, "s-1", "hi", model="custom/x")
    assert captured["data"]["model"] == "custom/x"
    door.send(ctx, "s-1", "hi")
    assert "model" not in captured["data"]


def test_new_session_and_memory_writes_record_state_as_they_are_created(monkeypatch, ctx):
    """A write's own `sha256_after` is kept per path as the LATEST row (cleanup presents it as its compare-and-swap); an earlier one must not clobber it."""
    monkeypatch.setattr(door, "post_json", lambda ctx, path, data, timeout=30.0: (201, {"id": "s-9"}))
    assert door.new_session(ctx, "probe-x") == "s-9" and ctx.state["sessions"] == ["s-9"]

    def write(audit_id, sha, committed):
        monkeypatch.setattr(door, "get_json", lambda ctx, path, timeout=20.0: (
            200, [{"path": "memory/2026-09-24.md", "audit_id": audit_id, "sha256_after": sha,
                   "intent_ms": committed - 10, "committed_ms": committed}]))

    write("w-1", "sha-1", 20)
    door.memory_writes(ctx, trace_id="t-1")
    assert ctx.state["memory_write_last"] == {"memory/2026-09-24.md": {"sha256_after": "sha-1", "ts": 20, "audit_id": "w-1"}}
    write("w-2", "sha-2", 40)
    door.memory_writes(ctx, trace_id="t-2")
    assert ctx.state["memory_write_last"]["memory/2026-09-24.md"]["sha256_after"] == "sha-2"


def test_cleanup_runs_in_order_and_each_step_is_driven_by_the_record_it_kept(monkeypatch, ctx):
    """`cleanup` denies, then deletes tasks, then deletes sessions, and only what this run's own record named (not approval #8)."""
    order = []

    def fake_decide(ctx, approval_id, decision, **extra):
        assert decision == "deny"
        order.append(("deny", approval_id))
        return 200, {}

    def fake_delete_json(ctx, path, timeout=30.0):
        if path.startswith("/api/v1/schedule/tasks/"):
            order.append(("delete-task", path))
        elif path.startswith("/api/v1/sessions/"):
            order.append(("delete-session", path))
        else:
            raise AssertionError(path)
        return 200, {}

    monkeypatch.setattr(door, "pending_approvals", lambda ctx: [{"id": 7, "trace_id": "t-a"}, {"id": 8, "trace_id": "not-this-run"}])
    monkeypatch.setattr(door, "decide", fake_decide)
    monkeypatch.setattr(door, "delete_json", fake_delete_json)
    monkeypatch.setattr(door, "get_json", _get())
    ctx.state.update(traces=["t-a"], approvals_filed=[], tasks_created=["daily_task"],
                     sessions=["s-1", "s-2"], memory_write_last={}, memory_snapshot={})

    door.cleanup(ctx)

    kinds = [o[0] for o in order]
    assert kinds.index("deny") < kinds.index("delete-task") < kinds.index("delete-session")
    assert order.count(("deny", 7)) == 1
    assert not any(o == ("deny", 8) for o in order), "a row from a different run's trace"
    assert ("delete-task", "/api/v1/schedule/tasks/daily_task") in order
    assert ("delete-session", "/api/v1/sessions/s-1") in order
    assert ("delete-session", "/api/v1/sessions/s-2") in order


def test_cleanup_notes_restores_a_snapshotted_note_and_deletes_a_new_one(monkeypatch, ctx):
    """A snapshotted path is PUT back and a new one deleted, each with the sha `memory_writes()` already recorded, never a fresh read."""
    put_calls, delete_calls = [], []
    monkeypatch.setattr(door, "get_json", _get())
    monkeypatch.setattr(door, "put_json", lambda ctx, path, data, timeout=30.0: (put_calls.append((path, data)), (200, {}))[1])
    monkeypatch.setattr(door, "delete_json", lambda ctx, path, timeout=30.0: (delete_calls.append(path), (200, {}))[1])
    ctx.state["traces"] = []
    ctx.state["memory_write_last"] = {
        "memory/2026-09-24.md": {"sha256_after": "sha-after-probes-write", "ts": 1},
        "memory/people/ada.md": {"sha256_after": "sha-ada", "ts": 1}}
    ctx.state["memory_snapshot"] = {"memory/2026-09-24.md": {"sha256": "sha-before", "text": "# 2026-09-24\noriginal\n"}}

    door._cleanup_notes(ctx)

    assert put_calls == [("/api/v1/memory/notes/memory/2026-09-24.md",
                          {"text": "# 2026-09-24\noriginal\n", "expected_sha256": "sha-after-probes-write"})]
    assert delete_calls == ["/api/v1/memory/notes/memory/people/ada.md?sha=sha-ada"]


def test_cleanup_notes_leaves_a_note_alone_on_409_and_prints_both_shas(monkeypatch, ctx, capsys):
    """Someone wrote after the probe: the 409's two shas are printed, and cleanup neither retries nor forces the write."""
    monkeypatch.setattr(door, "get_json", _get())
    monkeypatch.setattr(door, "put_json", lambda ctx, path, data, timeout=30.0: (409, {
        "error": "changed", "detail": "changed",
        "hint": json.dumps({"expected_sha256": "sha-probe-left", "found_sha256": "sha-owner-wrote"})}))
    ctx.state["traces"] = []
    ctx.state["memory_write_last"] = {"MEMORY.md": {"sha256_after": "sha-probe-left", "ts": 1}}
    ctx.state["memory_snapshot"] = {"MEMORY.md": {"sha256": "s", "text": "# MEMORY\n"}}

    door._cleanup_notes(ctx)

    out = capsys.readouterr().out
    assert "MEMORY.md" in out and "sha-probe-left" in out and "sha-owner-wrote" in out
    assert "left" in out.lower()


def test_cleanup_notes_never_calls_delete_on_memory_md(monkeypatch, ctx):
    """`folder.delete` refuses `MEMORY.md`, so cleanup never attempts a DELETE for one this run wrote that was absent from the snapshot."""
    def fake_delete_json(ctx, path, timeout=30.0):
        raise AssertionError(f"MEMORY.md must never be sent to DELETE: {path}")

    monkeypatch.setattr(door, "get_json", _get(**{NOTE: (200, {})}))
    monkeypatch.setattr(door, "delete_json", fake_delete_json)
    ctx.state["traces"] = []
    ctx.state["memory_write_last"] = {"MEMORY.md": {"sha256_after": "sha-new"}}
    ctx.state["memory_snapshot"] = {}

    door._cleanup_notes(ctx)


def test_snapshot_memory_records_whether_memory_md_existed(monkeypatch, ctx):
    """A direct GET of `MEMORY.md` (404 reads as absent), not an inference from the listing."""
    monkeypatch.setattr(door, "get_json", lambda ctx, path, timeout=20.0: (
        (200, {"notes": []}) if path == "/api/v1/memory/notes" else (404, None)))
    snap = door.snapshot_memory(ctx)
    assert ctx.state["memory_md_existed"] is False
    assert "MEMORY.md" not in snap

    monkeypatch.setattr(door, "get_json", _get(**{
        "/api/v1/memory/notes": (200, {"notes": []}),
        NOTE: (200, {"sha256": "sha-mem", "text": "# MEMORY\n- a claim\n"})}))
    snap = door.snapshot_memory(ctx)
    assert ctx.state["memory_md_existed"] is True
    assert snap["MEMORY.md"] == {"sha256": "sha-mem", "text": "# MEMORY\n- a claim\n"}


def test_cleanup_reverts_decision_traces_newest_first_before_restoring_notes(monkeypatch, ctx):
    order = []
    monkeypatch.setattr(door, "pending_approvals", lambda ctx: [])
    monkeypatch.setattr(door, "post_json", lambda ctx, path, data, timeout=30.0: (
        order.append(("revert", path)), (200, {"undone": [{"path": "memory/2026-09-24.md", "audit_id": "a1"}]}))[1])
    monkeypatch.setattr(door, "get_json", _get())
    monkeypatch.setattr(door, "put_json", lambda ctx, path, data, timeout=30.0: (order.append(("restore", path)), (200, {}))[1])
    monkeypatch.setattr(door, "delete_json", _ok)
    ctx.state.update(
        traces=["trace-old"], approvals_filed=[], tasks_created=[], sessions=[],
        decision_traces=["trace-old", "trace-new"],
        memory_write_last={"memory/2026-09-24.md": {"sha256_after": "sha-after"}},
        memory_snapshot={"memory/2026-09-24.md": {"sha256": "s", "text": "original\n"}})

    door.cleanup(ctx)

    assert [p for kind, p in order if kind == "revert"] == ["/api/v1/memory/changes/trace-new/revert",
                                                            "/api/v1/memory/changes/trace-old/revert"], "the newer trace is reverted first"
    kinds = [kind for kind, _ in order]
    assert kinds.index("revert") < kinds.index("restore"), "reverts must happen before the snapshot-based restore"
    assert ctx.state["decision_traces_settled"] == {"trace-old", "trace-new"}


def test_cleanup_decision_trace_revert_409_is_printed_and_cleanup_continues(monkeypatch, ctx, capsys):
    monkeypatch.setattr(door, "pending_approvals", lambda ctx: [])
    monkeypatch.setattr(door, "post_json", lambda ctx, path, data, timeout=30.0: (
        (409, {"error": "conflict", "detail": "changed since that write"}) if path == "/api/v1/memory/changes/trace-a/revert"
        else (200, {"undone": []})))
    monkeypatch.setattr(door, "get_json", _get(**{"/api/v1/memory/changes": (200, [])}))
    monkeypatch.setattr(door, "put_json", _ok)
    monkeypatch.setattr(door, "delete_json", _ok)
    ctx.state.update(traces=[], approvals_filed=[], tasks_created=[], sessions=[],
                     decision_traces=["trace-a", "trace-b"], memory_write_last={}, memory_snapshot={})

    door.cleanup(ctx)

    out = capsys.readouterr().out
    assert "trace-a" in out and "409" in out
    assert "cleanup: reverted run trace-b" in out
    assert ctx.state["decision_traces_settled"] == {"trace-b"}


@pytest.mark.parametrize("settled,named,not_named", [
    (set(), {"trace-30", "trace-31"}, {"trace-other"}),
    ({"trace-30"}, {"trace-31"}, {"trace-30", "trace-other"}),
])
def test_cleanup_decision_residue_names_only_this_runs_unsettled_traces(monkeypatch, ctx, capsys, settled, named, not_named):
    ctx.state["decision_traces"] = ["trace-30", "trace-30", "trace-31"]
    ctx.state["decision_traces_settled"] = settled
    monkeypatch.setattr(door, "get_json", lambda ctx, path, timeout=20.0: (200, [
        {"run": "trace-30", "decisions": [{"claim": "a"}, {"claim": "b"}]},
        {"run": "trace-31", "decisions": [{"claim": "c"}]},
        {"run": "trace-other", "decisions": [{"claim": "d"}]},
    ]))
    door._cleanup_decision_residue(ctx)
    out = capsys.readouterr().out
    assert all(t in out for t in named)
    assert not any(t in out for t in not_named)
    assert "could not revert" in out.lower()
