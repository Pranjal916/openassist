"""`fetch_source` streams a download to disk (core/agent/fetchsource.py, core/security/gateway_execute.py, core/sandbox/runner/server.py)."""

from __future__ import annotations

import hashlib
import io
import json
import os
import struct
import tarfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from core.agent import fetchsource as fs
from core.sandbox.runner import server as runner_server
from core.security import gateway_client
from core.security.gateway_execute import SOURCE_CONTENT_TYPE

_HEAD = {"version": 1, "decision": {"decision": "allow", "rule": "allowlist", "reason": ""}, "ran": True, "status": 200,
         "final_url": "https://codeload.github.com/example-org/example-agent/tar.gz/HEAD"}


def _frame(kind: bytes, payload: bytes) -> bytes:
    return kind + struct.pack(">I", len(payload)) + payload


def _tarball(size: int) -> bytes:
    """A real gzipped tar of one folder, `example-agent-main/`, holding `size` bytes nothing compresses."""
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w:gz", compresslevel=1) as tar:
        tar.addfile(tarfile.TarInfo("example-agent-main/"))
        blob = os.urandom(size)
        info = tarfile.TarInfo("example-agent-main/weights.bin")
        info.size = len(blob)
        tar.addfile(info, io.BytesIO(blob))
    return raw.getvalue()


@pytest.fixture
def gateway(monkeypatch):
    """A local stand-in for the sentinel's /execute: `answer` is the list of frames (or a callable writing to the socket) it sends."""
    state = {"frames": [], "asked": 0}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            self.rfile.read(int(self.headers.get("Content-Length") or 0))
            state["asked"] += 1
            self.send_response(200)
            self.send_header("Content-Type", SOURCE_CONTENT_TYPE)
            self.end_headers()
            for frame in state["frames"]:
                self.wfile.write(frame)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("OPENASSIST_GATEWAY_URL", f"http://127.0.0.1:{server.server_address[1]}")
    monkeypatch.setenv("OPENASSIST_SANDBOX_DRIVER", "host")
    monkeypatch.setattr(gateway_client, "_bearer", lambda: "a-turn-capability")
    yield state
    server.shutdown()


def _perform(tmp_path, source="github:example-org/example-agent"):
    return fs.perform({"source": source}, ns="work", cwd=tmp_path, wall_s=120.0, trace_id="t", span_id="s",
                      unattended=False, influenced_by=(), conn=None, fields={})


def test_a_tarball_over_the_old_bound_lands_whole_in_sources_and_is_unpacked_into_its_folder(gateway, tmp_path, monkeypatch):
    monkeypatch.setattr(fs, "workspace", lambda: tmp_path)
    body = _tarball(40 << 20)                                           # over the 32 MB a download could be
    data = [_frame(b"D", body[at:at + (1 << 20)]) for at in range(0, len(body), 1 << 20)]
    gateway["frames"] = [_frame(b"H", json.dumps(_HEAD).encode()), *data,
                         _frame(b"T", json.dumps({"total": len(body), "cap": 200 << 20}).encode())]
    puts, written = [], hashlib.sha256()
    real = fs.sandbox.current

    class Counting:
        def put(self, path, data, **kw):
            puts.append(len(data))
            written.update(data)
            return real().put(path, data, **kw)

        def unpack(self, path, **kw):
            return real().unpack(path, **kw)

    monkeypatch.setattr(fs.sandbox, "current", lambda: Counting())
    ran, rendered = _perform(tmp_path)
    folder = tmp_path / "example-agent-main"
    assert ran.ran and (folder / "weights.bin").stat().st_size == 40 << 20, rendered
    assert written.digest() == hashlib.sha256(body).digest()
    assert not (tmp_path / "sources" / "example-agent-main.tar.gz").exists(), "the archive is removed once it is unpacked"
    assert len(puts) > 1 and max(puts) <= fs.PIECE_BYTES * 2, "the file was written in pieces, never whole"
    assert f"Unpacked to {folder} (1 files)" in rendered and "cd example-agent-main" in rendered and "No tar needed" in rendered
    assert "tar xzf" not in rendered


def test_a_tarball_over_the_bound_is_refused_with_its_size_the_bound_and_pypi(gateway, tmp_path, monkeypatch):
    monkeypatch.setattr(fs, "workspace", lambda: tmp_path)
    gateway["frames"] = [_frame(b"H", json.dumps(_HEAD).encode()),
                         _frame(b"T", json.dumps({"dropped": 5_000_000, "total": 214_715_200, "cap": 209_715_200}).encode())]
    ran, rendered = _perform(tmp_path)
    text = str(rendered)
    assert "214,715,200 bytes (205 MB)" in text and "209,715,200 bytes (200 MB)" in text and "edge.source_bytes_max" in text
    assert "pypi:<name>" in text and getattr(rendered, "reason", "") == "http_error"
    assert not list((tmp_path / "sources").glob("*")) if (tmp_path / "sources").exists() else True


def test_a_stream_that_breaks_part_way_leaves_no_file(gateway, tmp_path, monkeypatch):
    monkeypatch.setattr(fs, "workspace", lambda: tmp_path)
    monkeypatch.setattr(fs, "PIECE_BYTES", 1 << 20)                    # so a piece is written before the break
    body = _tarball(6 << 20)
    gateway["frames"] = [_frame(b"H", json.dumps(_HEAD).encode()), _frame(b"D", body[:1 << 20]), _frame(b"D", body[1 << 20:2 << 20]),
                         b"D\x00\x10"]                                    # cut inside a frame's header
    ran, rendered = _perform(tmp_path)
    assert "stopped part way" in str(rendered)
    assert not list((tmp_path / "sources").glob("*"))


def test_a_piece_that_cannot_be_written_part_way_leaves_no_file(gateway, tmp_path, monkeypatch):
    monkeypatch.setattr(fs, "workspace", lambda: tmp_path)
    monkeypatch.setattr(fs, "PIECE_BYTES", 1 << 20)
    body = _tarball(6 << 20)
    gateway["frames"] = [_frame(b"H", json.dumps(_HEAD).encode()), *[_frame(b"D", body[at:at + (1 << 20)]) for at in range(0, len(body), 1 << 20)],
                         _frame(b"T", json.dumps({"total": len(body), "cap": 200 << 20}).encode())]
    real = fs.sandbox.current
    writes = []

    class FillsUp:
        def put(self, path, data, **kw):
            writes.append(len(data))
            return "no space left on device" if len(writes) == 3 and data else real().put(path, data, **kw)

    monkeypatch.setattr(fs.sandbox, "current", lambda: FillsUp())
    ran, rendered = _perform(tmp_path)
    assert "could not be written to the workspace" in str(rendered) and len(writes) > 3, (writes, rendered)
    assert not list((tmp_path / "sources").glob("*")), "a truncated download stayed in sources/"


def test_the_runner_appends_a_piece_only_where_the_file_ends_and_drops_a_file(tmp_path, monkeypatch):
    monkeypatch.setattr(runner_server, "_workspace_root", lambda: tmp_path)
    put = lambda data, **kw: runner_server.handle_put({"put": True, "path": "run/sources/x.tar.gz",     # noqa: E731
                                                      "data": __import__("base64").b64encode(data).decode(), **kw})
    assert put(b"abc") == {"written": 3}
    assert put(b"def", offset=3) == {"written": 3}
    assert "does not follow" in put(b"zzz", offset=1)["error"]
    assert (tmp_path / "run/sources/x.tar.gz").read_bytes() == b"abcdef"
    assert "would be over" in put(b"x", offset=runner_server.FILE_BYTES_MAX)["error"]
    assert put(b"", drop=True) == {"written": 0} and not (tmp_path / "run/sources/x.tar.gz").exists()
