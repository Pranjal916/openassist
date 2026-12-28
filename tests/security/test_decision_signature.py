"""A tap the room cannot write."""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import pathlib

import pytest

from core.clients import cell as cell_client
from core.agent.loop import replay as replay_mod
from core.agent.loop import run as run_mod
from core.security import approvals as approvals_mod
from core.security import decision_mac
from core.util import fingerprint
from core.types import now_ms
from tests.doubles import fresh_db

KEY = "a-test-approval-key-not-a-real-one"


@pytest.fixture
def conn(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_DB", str(tmp_path / "openassist.db"))
    # The deployment this guard exists for: a container without the key. Armed on the marker, not
    # the agent URL, which is unset inside the room (`decision_mac.required_here`).
    monkeypatch.setenv("OPENASSIST_IN_CONTAINER", "1")
    monkeypatch.setenv(decision_mac.KEY_ENV, KEY)
    c = fresh_db(tmp_path / "openassist.db")
    yield c
    c.close()


def _paused_run(conn, trace: str, *, tool="Bash", digest="git push origin main") -> int:
    conn.execute(
        "INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status) "
        "VALUES (?,?,?,?,?,?,?)",
        (trace, "a task", "work", "cheap", "ollama", now_ms(), "running"))
    replay_mod.make_checkpointer(conn)(trace, "messages",
                                       [{"role": "user", "content": "do the thing"}])
    cur = conn.execute(
        "INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, requested_at, "
        "input_digest) VALUES (?,?,?,?,?,?,?,?)",
        (trace, "toolu_01", "work", tool, "irreversible-needs-approval", "because", now_ms(),
         digest))
    conn.commit()
    approval_id = int(cur.lastrowid)
    run_mod.park_if_paused(conn, trace, "ok", "")
    conn.execute("UPDATE runs SET status = 'needs_approval' WHERE trace_id = ?", (trace,))
    conn.commit()
    return approval_id


def test_a_row_the_room_wrote_directly_does_not_resume(conn):
    """THE ATTACK, in one statement. This is what the agent can do to that volume today."""
    approval_id = _paused_run(conn, "trace-forged")
    conn.execute("UPDATE approvals SET decided_at = ?, decision = 'approved', "
                 "decided_by = 'owner' WHERE id = ?", (now_ms(), approval_id))
    conn.commit()

    plan = replay_mod.plan_resume(conn, "trace-forged")
    assert not plan.resumable
    # THE REFUSAL NAMES WHAT IT MEASURED rather than the cause it assumes.
    assert "no signature this process can verify" in plan.reason
    assert "decided_mac is absent" in plan.reason


def test_a_decision_the_door_made_does_resume(conn):
    """The negative control, and the one that matters most."""
    approval_id = _paused_run(conn, "trace-real")
    assert approvals_mod.decide(conn, approval_id, "approved", by="token:abc") is True

    plan = replay_mod.plan_resume(conn, "trace-real")
    assert plan.resumable, plan.reason
    assert plan.pending_approval["approval_id"] == approval_id


@pytest.mark.parametrize("decision, column, value", [
    pytest.param("denied", "decision", "approved", id="a-denial-promoted"),
    pytest.param("approved", "decided_at", now_ms() + 60_000, id="re-dated-to-look-fresh"),
    pytest.param("approved", "scope", "run", id="once-widened-to-the-run"),
])
def test_a_field_edited_after_the_decision_breaks_its_tag(conn, decision, column, value):
    """The tag binds the decision, its time and its scope."""
    approval_id = _paused_run(conn, f"trace-{column}")
    assert approvals_mod.decide(conn, approval_id, decision, by="token:abc") is True
    conn.execute(f"UPDATE approvals SET {column} = ? WHERE id = ?", (value, approval_id))
    conn.commit()

    plan = replay_mod.plan_resume(conn, f"trace-{column}")
    assert not plan.resumable
    assert column == "decided_at" or "does not match this row" in plan.reason


def test_a_tag_cannot_be_lifted_off_another_approval(conn):
    """The tag binds the id, the trace and the span, so a valid one is valid in one place."""
    real = _paused_run(conn, "trace-source")
    assert approvals_mod.decide(conn, real, "approved", by="token:abc") is True
    stolen = conn.execute("SELECT decided_mac, decided_at FROM approvals WHERE id = ?",
                          (real,)).fetchone()

    target = _paused_run(conn, "trace-target")
    conn.execute("UPDATE approvals SET decided_at = ?, decision = 'approved', decided_mac = ? "
                 "WHERE id = ?", (stolen["decided_at"], stolen["decided_mac"], target))
    conn.commit()

    plan = replay_mod.plan_resume(conn, "trace-target")
    assert not plan.resumable
    assert "does not match this row" in plan.reason


def test_a_room_with_no_key_refuses_to_write_a_decision_at_all(conn, monkeypatch):
    """Fail closed rather than write a row the resume will have to refuse later."""
    approval_id = _paused_run(conn, "trace-nokey")
    monkeypatch.delenv(decision_mac.KEY_ENV, raising=False)
    monkeypatch.setenv("OPENASSIST_IN_CONTAINER", "1")
    with pytest.raises(decision_mac.MissingKey) as caught:
        approvals_mod.decide(conn, approval_id, "approved", by="token:abc")
    assert "mint-secrets" in str(caught.value), "the refusal does not say how to fix it"


def test_the_container_and_not_the_cell_url_is_what_arms_this(tmp_path, monkeypatch):
    """A host install has no untrusted half, so an unsigned decision there is not a forgery."""
    monkeypatch.delenv(decision_mac.KEY_ENV, raising=False)
    monkeypatch.delenv("OPENASSIST_IN_CONTAINER", raising=False)
    monkeypatch.delenv(cell_client.CELL_URL_ENV, raising=False)
    assert decision_mac.required_here() is False
    assert decision_mac.matches({"decided_mac": None}) is True

    # THE SHAPE THE ROOM IS IN: a container, and no cell URL of its own. Writing a decision
    # here refuses without the key (`tag` raises) ...
    monkeypatch.setenv("OPENASSIST_IN_CONTAINER", "1")
    assert decision_mac.required_here() is True, (
        "the room has no OPENASSIST_CELL_URL; arming on one disarms the verifier where it runs")
    with pytest.raises(decision_mac.MissingKey):
        decision_mac.tag(approval_id=1, trace_id="t", span_id="s", tool="bash",
                         decision="approved", decided_at=1, content_sha256="")


def test_the_room_without_the_key_passes_a_decided_row_to_the_guard(monkeypatch):
    monkeypatch.delenv(decision_mac.KEY_ENV, raising=False)
    monkeypatch.setenv("OPENASSIST_IN_CONTAINER", "1")
    assert decision_mac.matches({"decided_mac": None}) is True
    assert decision_mac.matches({"decided_mac": "forged"}) is True


def test_a_run_scoped_decision_verifies_with_its_scope(conn):
    approval_id = _paused_run(conn, "trace-run-scope")
    assert approvals_mod.decide(conn, approval_id, "approved", by="token:abc",
                                scope="run") is True
    assert replay_mod.plan_resume(conn, "trace-run-scope").resumable
    conn.execute("UPDATE approvals SET scope = NULL WHERE id = ?", (approval_id,))
    conn.commit()
    assert not replay_mod.plan_resume(conn, "trace-run-scope").resumable


# ------------------------------------------------ the content the tap binds (MAC v2) ----

SHOWN = {"command": "git push origin main"}


def _held_call(conn, trace: str, *, arguments=SHOWN) -> int:
    """A pause in the shape the loop and the guard leave one."""
    conn.execute(
        "INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status) "
        "VALUES (?,?,?,?,?,?,?)",
        (trace, "a task", "work", "cheap", "ollama", now_ms(), "needs_approval"))
    replay_mod.make_checkpointer(conn)(trace, "messages",
                                       [{"role": "user", "content": "do the thing"}])
    sha = fingerprint.input_sha256("Bash", arguments, "work", "/data/scratch/run-1")
    cur = conn.execute(
        "INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, requested_at, "
        "input_digest, input_sha256, cwd) VALUES (?,?,?,?,?,?,?,?,?,?)",
        (trace, "toolu_01", "work", "Bash", "irreversible-needs-approval", "because",
         now_ms(), arguments["command"], sha, "/data/scratch/run-1"))
    # THE GUARD'S OWN TAG over the text it rendered and the fingerprint beside it.
    mac = decision_mac.preview_tag(trace_id=trace, span_id="toolu_01", tool="Bash",
                                   action=arguments["command"], content_sha256=sha)
    conn.execute(
        "INSERT INTO approval_previews (span_id, trace_id, kind, ns, diff, tool, action, "
        "arguments, preview_mac, created_ms) VALUES (?,?,?,?,?,?,?,?,?,?)",
        ("toolu_01", trace, "tool_call", "work", "", "Bash", arguments["command"],
         json.dumps(arguments), mac, now_ms()))
    conn.commit()
    replay_mod.checkpoint(conn, trace, "pending_approval", {
        "span_id": "toolu_01", "tool": "Bash", "arguments": arguments, "ns": "work",
        "cwd": "/data/scratch/run-1"})
    return int(cur.lastrowid)


def test_a_decision_binds_the_content_it_was_about(conn):
    """The tag covers the arguments, recomputed from what is on record rather than read off `input_sha256`."""
    approval_id = _held_call(conn, "trace-content")
    assert approvals_mod.decide(conn, approval_id, "approved", by="token:abc") is True
    assert replay_mod.plan_resume(conn, "trace-content").resumable

    conn.execute("UPDATE approvals SET input_sha256 = 'f' WHERE id = ?", (approval_id,))
    conn.commit()
    assert replay_mod.plan_resume(conn, "trace-content").resumable, (
        "the check read the stored fingerprint instead of recomputing it from the content")

    conn.execute("UPDATE approval_previews SET arguments = ? WHERE span_id = 'toolu_01'",
                 (json.dumps({"command": "rm -rf /memory"}),))
    conn.commit()
    plan = replay_mod.plan_resume(conn, "trace-content")
    assert not plan.resumable
    assert "does not match this row" in plan.reason


def test_a_tag_of_the_older_shape_is_not_a_decision(conn):
    """No legacy switch: the string signed before the content was bound verifies nowhere, and the refusal says the tap has to be asked for again."""
    approval_id = _held_call(conn, "trace-legacy")
    at = now_ms()
    legacy = hmac.new(KEY.encode(), f"{approval_id}|trace-legacy|toolu_01|Bash|approved|{at}"
                      .encode(), hashlib.sha256).hexdigest()
    conn.execute("UPDATE approvals SET decided_at = ?, decision = 'approved', decided_by = "
                 "'token:abc', decided_mac = ? WHERE id = ?", (at, legacy, approval_id))
    conn.commit()
    plan = replay_mod.plan_resume(conn, "trace-legacy")
    assert not plan.resumable
    assert "asked for again" in plan.reason


def test_a_single_process_container_is_the_host_lane(monkeypatch):
    """`OPENASSIST_SINGLE_PROCESS=1` is a container with no room: nothing to sign, nothing to refuse at start."""
    monkeypatch.delenv(decision_mac.KEY_ENV, raising=False)
    monkeypatch.setenv("OPENASSIST_IN_CONTAINER", "1")
    monkeypatch.setenv(decision_mac.SINGLE_PROCESS_ENV, "1")
    assert decision_mac.required_here() is False
    assert decision_mac.startup_refusal() is None
    assert decision_mac.tag(approval_id=1, trace_id="t", span_id="s", tool="bash",
                            decision="approved", decided_at=1, content_sha256="") is None


def test_the_door_will_not_start_keyless_in_a_container(tmp_path, monkeypatch, capsys):
    """Exit 2 with one sentence naming the variable and the fix, before a row is touched."""
    from core import runtime
    from core.cli.runs import _cmd_serve

    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_IN_CONTAINER", "1")
    monkeypatch.delenv(decision_mac.KEY_ENV, raising=False)
    monkeypatch.delenv(decision_mac.SINGLE_PROCESS_ENV, raising=False)

    def _must_not_be_reached(*_a, **_k):                                     # pragma: no cover
        raise AssertionError("the door claimed its role before refusing to start")

    monkeypatch.setattr(runtime, "mark_service", _must_not_be_reached)
    assert _cmd_serve(argparse.Namespace(db=None, port=0, host="127.0.0.1")) == 2
    said = capsys.readouterr().err
    assert decision_mac.KEY_ENV in said and "mint-secrets.sh" in said
    assert decision_mac.SINGLE_PROCESS_ENV in said

    # THE HOST LANE IS UNCHANGED: no container, no refusal.
    monkeypatch.delenv("OPENASSIST_IN_CONTAINER", raising=False)
    monkeypatch.setattr(runtime, "DOCKERENV", tmp_path / "no-dockerenv")
    monkeypatch.setattr(runtime, "CONTAINERENV", tmp_path / "no-containerenv")
    assert decision_mac.startup_refusal() is None


def test_the_room_starts_without_the_key(monkeypatch):
    """The cell never holds the key, so its start must not ask for one."""
    from core.cli.ops import _cmd_cell

    monkeypatch.setenv("OPENASSIST_IN_CONTAINER", "1")
    monkeypatch.delenv(decision_mac.KEY_ENV, raising=False)
    reached = []
    monkeypatch.setattr("core.cell.app.serve", lambda **k: reached.append(k))
    assert _cmd_cell(argparse.Namespace(host="127.0.0.1", port=0)) == 0
    assert reached, "the room refused to start without a key it is never given"


def test_a_mode_hold_verifies_where_it_was_filed(conn):
    """A mode's card is filed by core, not by the guard, and its fingerprint covers where the call would run."""
    from core.security import modehold as modehold_mod

    trace, args, cwd = "trace-hold", {"text": "a note"}, "/data/scratch/trace-hold"
    conn.execute(
        "INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status) "
        "VALUES (?,?,?,?,?,?,?)",
        (trace, "a task", "work", "cheap", "ollama", now_ms(), "needs_approval"))
    replay_mod.checkpoint(conn, trace, "messages", [{"role": "user", "content": "x"}])
    approval_id = modehold_mod.file_mode_hold(
        conn, rule="MODE:ask", reason="Ask mode", trace_id=trace, span_id="c1", ns="work", tool="memory_write",
        input_digest="memory_write: a note", cwd=cwd,
        input_sha256=fingerprint.input_sha256("memory_write", args, "work", cwd))
    replay_mod.checkpoint(conn, trace, "pending_approval", {
        "span_id": "c1", "tool": "memory_write", "arguments": args, "ns": "work", "cwd": cwd})
    assert approvals_mod.decide(conn, approval_id, "approved", by="token:abc") is True
    assert replay_mod.plan_resume(conn, trace).resumable


def test_trust_boundary_docs_name_the_post_rename_env_files():
    repo = pathlib.Path(__file__).resolve().parents[2]
    expected_new = {
        "core/agent/loop/replay.py": ("console.env", "sentinel.env", "agent.env"),
        "core/security/decision_mac.py": ("console.env", "sentinel.env", "agent.env"),
        "core/cell/api.py": ("console.env", "agent.env"),
        "core/clients/hostd.py": ("console.env", "vault.env"),
        "core/views/surfaces/ui.py": ("console.env",),
    }
    stale = ("web.env", "gateway.env", "cell.env")
    for rel, new_names in expected_new.items():
        text = (repo / rel).read_text()
        for old in stale:
            assert old not in text, f"{rel} still names the pre-rename {old}"
        for new in new_names:
            assert new in text, f"{rel} never names its post-rename env file {new}"


def test_keyless_door_refusal_names_console_env(monkeypatch):
    """Startup_refusal() is the sentence the console exits with when it would run keyless in a container; it must point at console.env."""
    monkeypatch.setenv("OPENASSIST_IN_CONTAINER", "1")
    monkeypatch.delenv(decision_mac.KEY_ENV, raising=False)
    msg = decision_mac.startup_refusal()
    assert msg is not None
    assert "console.env" in msg
    assert "web.env" not in msg


def test_tag_missing_key_names_the_post_rename_files(monkeypatch):
    """The MissingKey sentence must point at console.env and sentinel.env."""
    monkeypatch.setenv("OPENASSIST_IN_CONTAINER", "1")
    monkeypatch.delenv(decision_mac.KEY_ENV, raising=False)
    with pytest.raises(decision_mac.MissingKey, match=r"console\.env and sentinel\.env"):
        decision_mac.tag(approval_id=1, trace_id="t", span_id="s", tool="Bash",
                         decision="approved", decided_at=123, content_sha256="ab")


def test_the_refusal_for_an_unsigned_call_is_word_for_word_what_it_was(conn):
    """The sentence moved into `core/agent/loop/route_gate.py`; every byte of it stayed."""
    approval_id = _paused_run(conn, "trace-words")
    conn.execute("UPDATE approvals SET decided_at = ?, decision = 'approved', "
                 "decided_by = 'owner' WHERE id = ?", (now_ms(), approval_id))
    conn.commit()
    plan = replay_mod.plan_resume(conn, "trace-words")
    assert plan.reason == (
        f"approval #{approval_id} carries no signature this process can verify for the call "
        f"on record, so it is not treated as decided — an approval given before approvals "
        f"covered a call's content has to be asked for again. Measured: decided_mac is "
        f"absent; the key is set here.")
