"""Outbound seams to the other processes: credentials (`hostd`), the room (`cell`), and the door (`web`).

Each owns one boundary's request/response shape: one address, one bearer, one error taxonomy. What the
other process does with a request, and anything about runs, models or memory, lives above.
"""

__all__ = ["cell", "hostd", "hostd_api", "web"]
