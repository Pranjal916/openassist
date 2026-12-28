"""A change the sentinel let through as the workspace's own runs only where it really lands
inside the workspace.
"""

from __future__ import annotations

import base64
import json
import os
import shutil
import tarfile

import pytest

from core.sandbox.runner import protocol
from core.sandbox.runner import server as server_mod


@pytest.fixture
def ws(tmp_path, monkeypatch):
    """A workspace with a run folder holding `build` (a real folder), `link` (pointing out of the workspace) and `inner` (pointing at a sibling inside it), and the outside folder the link reaches with a file in it."""
    root = tmp_path / "workspace"
    run = root / "run"
    (run / "build").mkdir(parents=True)
    (run / "build" / "artifact.o").write_text("x")
    (root / "sibling").mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep.txt").write_text("owner's")
    (run / "link").symlink_to(outside)
    (run / "inner").symlink_to(root / "sibling")
    monkeypatch.setenv(protocol.WORKSPACE_ENV, str(root))
    monkeypatch.setenv("PATH", os.environ.get("PATH", "/usr/bin:/bin"))
    monkeypatch.setattr(protocol, "_HOMES", {})
    return run.resolve(), outside.resolve()


def _ask(mint_ticket, command: str, cwd, contained, trace: str = "t-contained") -> dict:
    ticket = mint_ticket(command=command, cwd=str(cwd), trace_id=trace, contained=contained)
    return server_mod.handle_request({"command": command, "cwd": str(cwd), "timeout_s": 20, "trace_id": trace, "ticket": ticket})


def _said(reply: dict) -> str:
    return base64.b64decode(reply["output"] or "").decode()


def test_a_waived_destroy_through_a_link_out_of_the_workspace_runs_nothing(ws, mint_ticket):
    run, outside = ws
    for command, operand in (("rm -rf link/", run / "link"), ("rm -rf link/keep.txt", run / "link" / "keep.txt"), ("mv build link/", run / "link")):
        reply = _ask(mint_ticket, command, run, [str(run / "build"), str(operand)] if command.startswith("mv") else [str(operand)])
        assert reply["status"] == "exception" and reply["exit"] is None, (command, reply)
        assert "outside the workspace" in _said(reply) and str(outside) in _said(reply), _said(reply)
        assert reply["nonce"], "a refusal after the ticket verified is bound to its nonce for the outcome row"
    assert (outside / "keep.txt").read_text() == "owner's"
    assert (run / "build" / "artifact.o").exists()


def test_a_normal_workspace_destroy_and_a_link_inside_it_still_run(ws, mint_ticket):
    run, _ = ws
    reply = _ask(mint_ticket, "rm -rf build", run, [str(run / "build")])
    assert (reply["status"], reply["exit"]) == ("ok", 0), _said(reply)
    assert not (run / "build").exists()
    reply = _ask(mint_ticket, "rm -rf inner/", run, [str(run / "inner")])
    assert (reply["status"], reply["exit"]) == ("ok", 0), _said(reply)


@pytest.mark.skipif(shutil.which("tar") is None, reason="needs tar")
def test_an_extraction_placed_through_a_link_out_of_the_workspace_runs_nothing(ws, mint_ticket, tmp_path):
    run, outside = ws
    source = tmp_path / "payload.txt"
    source.write_text("unpacked")
    with tarfile.open(run / "a.tar", "w") as tar:
        tar.add(source, arcname="payload.txt")
    reply = _ask(mint_ticket, f"cd link && tar -xf {run}/a.tar", run, [str(run / "link")])
    assert reply["status"] == "exception" and "outside the workspace" in _said(reply), reply
    assert not (outside / "payload.txt").exists()
    (run / "real").mkdir()
    reply = _ask(mint_ticket, f"cd real && tar -xf {run}/a.tar", run, [str(run / "real")])
    assert (reply["status"], reply["exit"]) == ("ok", 0), _said(reply)
    assert (run / "real" / "payload.txt").read_text() == "unpacked"


@pytest.mark.skipif(shutil.which("tar") is None, reason="needs tar")
def test_a_link_an_archive_brought_in_takes_no_later_destroy_out_of_the_workspace(ws, mint_ticket, tmp_path):
    """A fetched archive holds `vendor -> outside`; once it is extracted the link is on this disk, and a destroy through it in any later turn is refused, as a link made any other way is."""
    run, outside = ws
    member = tarfile.TarInfo("vendor")
    member.type, member.linkname = tarfile.SYMTYPE, str(outside)
    with tarfile.open(run / "fetched.tgz", "w:gz") as tar:
        tar.addfile(member)
    reply = _ask(mint_ticket, "tar -xzf fetched.tgz && rm fetched.tgz", run, [str(run / "fetched.tgz")])
    assert (reply["status"], reply["exit"]) == ("ok", 0), _said(reply)
    assert (run / "vendor").is_symlink() and not (run / "fetched.tgz").exists()
    for command, operand in (("rm -rf vendor/", run / "vendor"), ("rm -rf vendor/keep.txt", run / "vendor" / "keep.txt")):
        reply = _ask(mint_ticket, command, run, [str(operand)])
        assert reply["status"] == "exception" and "outside the workspace" in _said(reply), (command, reply)
    assert (outside / "keep.txt").read_text() == "owner's"


def test_the_workspace_root_itself_and_a_dotdot_climb_are_not_inside_it(ws, mint_ticket):
    run, _ = ws
    for place in (str(run.parent), str(run / ".." / ".."), "../../x"):
        reply = _ask(mint_ticket, "true", run, [place])
        assert reply["status"] == "exception", (place, reply)


def test_the_requirement_is_read_from_the_signed_ticket_alone(ws, mint_ticket):
    """A request that carries `contained` itself is not read, and a ticket whose body drops it (the signature kept) is refused `bad_signature`."""
    run, outside = ws
    command = "rm -rf link/keep.txt"
    signed = mint_ticket(command=command, cwd=str(run), trace_id="t-strip", contained=[str(run / "link" / "keep.txt")])
    body, _, sig = signed.partition(".")
    claims = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
    del claims["contained"]
    stripped = base64.urlsafe_b64encode(json.dumps(claims).encode()).rstrip(b"=").decode() + "." + sig
    reply = server_mod.handle_request({"command": command, "cwd": str(run), "timeout_s": 20, "trace_id": "t-strip", "ticket": stripped})
    assert (reply["status"], reply.get("reason")) == ("refused", "bad_signature"), reply
    for bad in ("not-a-list", [7], [""]):
        reply = _ask(mint_ticket, command, run, bad, trace="t-bad")
        assert (reply["status"], reply.get("reason")) == ("refused", "bad_signature"), (bad, reply)
    assert (outside / "keep.txt").exists()
