"""The analyst's findings, its card's numbers, and a press to run it now. The GETs read what the
jobs wrote (`core/views/reads/analyst.py`). THE POST RUNS NOTHING HERE: it is `owner.run_job_now`, the one
Run-now path, so the daemon's clock runs it as `job:analyst`; a press while one is queued or running
is a 409.
"""
from __future__ import annotations

import contextlib

from fastapi import Request

from core.views import reads
from core.api.v1._base import _conn, guarded, router
from core.api.v1.owner import run_job_now
from core.views.reads import analyst as analyst_read


@router.get("/analyst/findings")
def analyst_findings(request: Request) -> dict:
    with contextlib.closing(_conn(request)) as c:
        return reads.analyst_dict(c)


@router.get("/analyst/status")
def analyst_status(request: Request) -> dict:
    with contextlib.closing(_conn(request)) as c:
        return reads.analyst_status(c)


@guarded.post("/analyst/run")
def run_analyst(request: Request) -> dict:
    pressed = run_job_now(request, analyst_read.JOB)
    return {"state": "running", "job": analyst_read.JOB, "occurrence": pressed["occurrence"]}
