"""Read models a screen consumes, in one package — what a human actually looks at.

`activity/` answers "what is happening, and what does it want from me?"; `live.py` is the
one SSE watcher every tab subscribes to; `ui.py` is mission control's shell over the
built bundle; `folders.py` is a place to put conversations; `plainspeak.py` says a
failure in this product's own voice. Does not own a conversation's own rows (`core.sessions`)
or a run's record (`core.runs`). Import-free on purpose: consumers import submodules by
full path, never a name off this package.
"""

__all__ = ["activity", "chrome", "folders", "live", "plainspeak", "ui"]
