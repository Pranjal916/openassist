"""Two rows written into one conversation at once both land."""

from __future__ import annotations

import threading
import time

from core.db import migrate as migrations
from core.sessions import store as sessions_mod
from tests.doubles import fresh_db


def test_an_answer_written_while_a_report_commits_lands_after_it(tmp_path):
    path = tmp_path / "t.db"
    conn = fresh_db(path)
    session = sessions_mod.create(conn, title="c")
    asked = sessions_mod.append(conn, session.id, "user", "Q")

    # A REPORT'S DELIVERY MID-WRITE, as `core.agent.subagents.delivery._append_once` holds it: the write lock taken, its row inserted, not yet committed.
    report = migrations.connect(path)
    report.execute("BEGIN IMMEDIATE")
    report.execute("INSERT INTO messages (session_id, seq, role, content, trace_id, created_ms, parent_id, kind, leg) "
                   "VALUES (?, 1, 'assistant', 'Background · a task · ok', 't-kid', 0, ?, 'subagent', 0)", (session.id, asked.id))
    report.execute("UPDATE sessions SET head_id = last_insert_rowid() WHERE id = ?", (session.id,))

    written: dict = {}

    def answer() -> None:
        own = migrations.connect(path)
        try:
            written["row"] = sessions_mod.append(own, session.id, "assistant", "the answer", trace_id="t-parent", status="ok")
        except Exception as exc:                                          # noqa: BLE001
            written["error"] = exc
        finally:
            own.close()

    writer = threading.Thread(target=answer)
    writer.start()
    time.sleep(0.3)             # the answer is waiting on the report's lock
    report.commit()
    report.close()
    writer.join(30)

    assert "error" not in written, written.get("error")
    rows = sessions_mod.messages_of(conn, session.id)
    assert [m.content for m in rows] == ["Q", "Background · a task · ok", "the answer"]
    assert rows[1].parent_id == asked.id and rows[2].parent_id == rows[1].id, "the answer follows the report, on the head's path"
