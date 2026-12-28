"""The scheduler: what OpenAssist does when nobody asked.

`schedule.py` is the due-occurrence math re-exported below; `daemon.py` ticks it through the `Loop` it is
handed (`loopport.py`); `queue`/`job`/`authored`/`liveness`/`output`/`hooks` are a job's queue, shape,
provenance, health and result; `ready` is whether what a run reaches answers yet; `honest` is whether an
`ok` run did its work; `outcomes` is the code a failed occurrence reads as; `selfwatch` ends the clock
when its loop stops coming round. A job's own code is `core.jobs`'; this package only decides when to call it.
"""

from core.jobs.scheduler.schedule import Job, load_jobs, next_after, occurrences_due, previous_due

__all__ = [
    "Job", "load_jobs", "next_after", "previous_due", "occurrences_due",
    "authored", "daemon", "honest", "hooks", "job", "liveness", "loopport", "outcomes", "output", "queue", "ready", "schedule", "script", "selfwatch", "sentence",
]
