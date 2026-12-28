"""Jobs the scheduler runs: ordinary code plus a schedule entry. `builtin.py` is the shipped jobs,
`manifest.py` a job's declared shape, `security.py` the advisory-feed job, `tidyplan.py` "Tidy memory now"
off the request, `modelswatch.py` the bell's model-call notes. `scheduler/` owns the clock and the schedule table; `goals/` is Today's strip.
"""

__all__ = ["analyst_config", "builtin", "chain", "chainstate", "embed", "manifest", "marks", "modelswatch", "ntfy",
           "security", "spacewatch", "fileindex", "tidyplan", "goals", "scheduler"]
