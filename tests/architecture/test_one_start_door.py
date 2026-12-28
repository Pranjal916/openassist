"""A room starts through the broker and nowhere else."""

from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BROKER = "core/rooms/app/broker.py"
#: The engine's own module calls `start` on docker-py's containers, not on the port.
ENGINE = "core/rooms/adapters/engine.py"


def starts_through_the_engine(source: str) -> bool:
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "start":
            receiver = node.func.value
            name = receiver.attr if isinstance(receiver, ast.Attribute) else getattr(receiver, "id", "")
            if name.lstrip("_") == "engine":
                return True
    return False


def doors() -> set[str]:
    return {str(path.relative_to(ROOT)) for path in sorted((ROOT / "core" / "rooms").rglob("*.py"))
            if starts_through_the_engine(path.read_text(encoding="utf-8"))}


def test_only_the_broker_asks_the_engine_to_start_a_room():
    assert doors() == {BROKER}


def test_the_scan_sees_every_spelling_of_the_call():
    for source in ("self._engine.start(room, spec)", "engine.start(room, spec, delivery)", "broker.engine.start(room, spec)"):
        assert starts_through_the_engine(source), source
    for source in ("self._engine.state(room)", "proxy.start()", "box.start()", "self._start_proxy(client, room, hosts)"):
        assert not starts_through_the_engine(source), source
