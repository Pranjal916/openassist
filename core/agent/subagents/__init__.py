"""Background tasks a turn starts: their own runs, with a parent link.

`tasks.py` is a subagent's whole lifecycle; `route.py` picks the role lever it answers on;
`escalate.py` is the one re-run a stuck `light` task earns; `reader.py` is the fork that reads
a plugin's output with no privilege; `sources.py` lists the pages it actually fetched;
`delivery.py`/`follower.py`/`retry.py`/`slots.py` are how a result gets back and what bounds how
many run at once; `join.py` is the wait for a turn's tasks, `followup.py` how a parent hears they ended (at its next step, or in a turn of its own), and what a resumed turn is told of the ones that ended while it waited on the owner. Does not run the parent turn — a sibling of `core.agent.loop`, which starts these and
reads them back.
"""

__all__ = ["delivery", "escalate", "follower", "followup", "heavy", "join", "reader", "retry", "route", "slots", "sources", "spawn", "tasks"]
