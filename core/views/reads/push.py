"""The SSE revision keys — an opaque version string per resource, the heart of the live push.

Split out of the flat `core/views/reads.py` —
one module per read subject, bodies moved verbatim. The package `__init__` re-exports
every public name, so all nine consumers kept their `core.views.reads` spelling. The module
docstring's rule is unchanged and worth restating: nothing in this package opens a
transaction or mutates a row.
"""

from __future__ import annotations

import sqlite3

from core.views.reads import contributed


def revisions(conn: sqlite3.Connection) -> dict[str, str]:
    """An opaque version string per resource — the heart of the live push.

    **The frames carry versions, not payloads.** A stream that pushed data would have to
    be lossless: drop one frame under backpressure and the tab is silently wrong until
    something else happens. A stream that pushes `{"runs": "412:3:9001"}` cannot be wrong
    in that way — the browser compares the string to what it last fetched and refetches
    through the view's own loader if it differs. A dropped frame costs one refresh cycle,
    never correctness, which is what makes the drop-oldest queue in `core/views/surfaces/live.py` safe.

    The strings are deliberately opaque. Nothing may parse them; they exist only to be
    compared for equality. That freedom is what lets a resource change how it detects
    change — `runs` counts live rows today and might hash statuses tomorrow — without a
    coordinated release of the browser code.

    One statement, all scalars indexed. This runs twice a second for the process's whole
    life, so it must not scan.
    """
    from core.proposals.proposals import APPLIABLE_KINDS

    appliable = tuple(sorted(APPLIABLE_KINDS))
    row = conn.execute(
        """
        SELECT
          (SELECT COALESCE(MAX(id), 0)         FROM events)     AS ev,
          (SELECT COUNT(*)                     FROM runs)       AS run_n,
          (SELECT COUNT(*) FROM runs WHERE status = 'running')  AS run_live,
          (SELECT COALESCE(MAX(id), 0)         FROM approvals)  AS ap,
          (SELECT COUNT(*) FROM approvals WHERE decided_at IS NULL) AS ap_open,
          (SELECT COALESCE(MAX(id), 0)         FROM proposals)  AS pr,
          (SELECT COUNT(*) FROM proposals WHERE status = 'pending') AS pr_open,
          -- Third copy of this list, historically. See core/views/surfaces/activity/counts.py: the literal
          -- outlived the set it copied and the badge disagreed with the panel.
          (SELECT COUNT(*) FROM proposals
            WHERE status = 'accepted' AND applied_ms IS NULL
              AND kind IN (%(appliable)s))                        AS pr_unapplied,
          (SELECT COALESCE(MAX(id), 0)         FROM job_runs)   AS jb,
          (SELECT COUNT(*) FROM job_runs WHERE status IN ('queued','running')) AS jb_live,
          (SELECT COALESCE(MAX(id), 0)         FROM operations) AS op,
          (SELECT COALESCE(MAX(updated_ms), 0) FROM operations) AS op_ts,
          (SELECT COUNT(*) FROM operations WHERE ended_ms IS NULL) AS op_open,
          (SELECT COUNT(*) FROM operations
            WHERE status = 'failed' AND acked_ms IS NULL) AS op_failed,
          (SELECT COALESCE(MAX(updated_ms), 0) FROM sessions)   AS se,
          -- A DELETE MOVES NEITHER OF THE OTHER TWO. `MAX(updated_ms)` only changes when
          -- the row removed happened to be the most recent one, so deleting an older
          -- conversation — or the last one out of a folder — left every other tab showing
          -- it, and showing a folder count that had nothing behind it.
          (SELECT COUNT(*)                     FROM sessions)   AS se_n,
          -- FOLDERS MOVE WHEN A CONVERSATION IS FILED, and `sessions.updated_ms`
          -- deliberately does not (see `sessions.file_session`), so without these two a
          -- move would be invisible to every tab except the one that made it. Two scalars
          -- over a table that holds a handful of rows.
          (SELECT COALESCE(MAX(updated_ms), 0) FROM folders)    AS fo,
          (SELECT COUNT(*)                     FROM folders)    AS fo_n,
          (SELECT COALESCE(MAX(id), 0)         FROM notes)      AS nt,
          -- A claim appended to an existing day's note is an UPDATE: it moves neither
          -- MAX(id) nor the count, so the write trail is what a memory view hears.
          (SELECT COUNT(*)                     FROM memory_writes) AS mw,
          (SELECT COALESCE(MAX(committed_ms), 0) FROM memory_writes) AS mw_ts,
          (SELECT COALESCE(MAX(id), 0)         FROM todos)      AS td,
          (SELECT COUNT(*) FROM todos WHERE done_ms IS NULL)    AS td_open,
          -- Two more, and they are the difference between a dump box and a dump box that
          -- lies. Classification writes `classified_ms`, `kind` and `ns`; research
          -- writes `researched_ms` and `report_slug`. NONE of those move MAX(id) or the
          -- open count, so a thought that settled one second after it was captured left
          -- every open tab reading "not looked at yet" until something else happened to
          -- bump the revision, which can take many minutes.
          (SELECT COALESCE(MAX(classified_ms), 0) FROM todos)   AS td_seen,
          (SELECT COALESCE(MAX(researched_ms), 0) FROM todos)   AS td_res,
          (SELECT COUNT(*) FROM todos
            WHERE report_slug IS NOT NULL OR research_error IS NOT NULL) AS td_ans,
          (SELECT COALESCE(MAX(id), 0)         FROM bench_runs) AS bn,
          -- Two scalars for the same reason as todos: a revoke changes neither the row
          -- count nor MAX(id), and a use bumps only use_count — so live-count plus
          -- total usage is what makes a revoked or freshly-used grant repaint.
          (SELECT COALESCE(MAX(id), 0)         FROM grants)     AS gr,
          (SELECT COUNT(*) FROM grants WHERE revoked_ms IS NULL) AS gr_live,
          (SELECT COALESCE(SUM(use_count), 0)  FROM grants)     AS gr_used
        """ % {"appliable": ",".join("?" * len(appliable))},
        appliable,
    ).fetchone()
    r = {k: int(row[k] or 0) for k in row.keys()}

    fixed = {
        "events":     f"{r['ev']}",
        "runs":       f"{r['run_n']}:{r['run_live']}:{r['ev']}",
        "approvals":  f"{r['ap']}:{r['ap_open']}",
        "proposals":  f"{r['pr']}:{r['pr_open']}:{r['pr_unapplied']}",
        "operations": f"{r['op']}:{r['op_ts']}:{r['op_open']}:{r['op_failed']}",
        "schedule":   f"{r['jb']}:{r['jb_live']}:{r['ap_open']}",
        "ledger":     f"{r['ev']}",
        # TWO scalars, and the second is why the rail can show a live conversation at all.
        # `MAX(updated_ms)` moves when a message is appended, which covers both ends of a
        # normal turn — but a run STARTS just after the question row lands, so a rail that
        # refetched on the append alone raced the `running` row and usually lost, and then
        # had nothing to bump it again until the answer arrived. Folding the live-run count
        # in makes "a run started" and "a run ended" events this resource hears about,
        # which is what `GET /sessions` now answers with (`shell/inflight.py`).
        # FIVE now: a count so a delete is noticed, and two for folders (migration 057),
        # because a conversation being filed changes no `sessions` column the first two can
        # see — on purpose, since filing must not reorder a list sorted by when each
        # conversation was last spoken in.
        "sessions":   f"{r['se']}:{r['se_n']}:{r['run_live']}:{r['fo']}:{r['fo_n']}",
        "memory":     f"{r['nt']}:{r['mw']}:{r['mw_ts']}",
        # Five scalars now, for one reason each: a new row, a tick, a verdict, a research
        # claim, and an answer landing. The first two were here from the start (MAX(id) alone
        # left a ticked item on screen); the last three arrived later, when the pipeline
        # was working perfectly and the screen simply never heard about it. The timestamps
        # are maxima rather than counts so that re-running a classification — which clears
        # the stamp and writes a later one — still moves the number.
        "todos":      f"{r['td']}:{r['td_open']}:{r['td_seen']}:{r['td_res']}:{r['td_ans']}",
        "bench":      f"{r['bn']}",
        "grants":     f"{r['gr']}:{r['gr_live']}:{r['gr_used']}",
        # Composite: anything that could change what the "what is happening now" panel
        # shows. Built from the same scalars rather than a second query — a revision that
        # cost its own round trip would defeat the point of having one.
        "activity": (f"{r['ap']}:{r['ap_open']}:{r['pr']}:{r['pr_open']}:{r['pr_unapplied']}:"
                     f"{r['op']}:{r['op_ts']}:{r['op_open']}:{r['op_failed']}:{r['run_live']}:"
                     f"{r['jb_live']}:{r['ev']}"),
    }

    # AND WHATEVER A CONTRIBUTED SURFACE REGISTERED. Merged AFTER the fixed set is built
    # and never inside the statement above, which is the whole safety of the arrangement:
    # a contributed reader cannot take the core query down with it, and one that throws
    # loses its own key while every other one still reaches the tab.
    #
    # This is the seam three proposed plugin architectures broke on. The keys here were
    # thirteen literals from one SELECT, so a contributed surface had no way to be told
    # anything had changed — and `setInterval` is banned, correctly, so "just poll" was
    # never the escape hatch it looked like. `core/views/reads/contributed.py` carries the
    # argument and the refusal for a name that shadows one of ours.
    fixed.update(contributed.extra_revisions(conn))
    return fixed
