# core.settings

The owner's preference table. Settings are not tools — not admitted, not offered to a
model, nothing here executes. Does not own a lever's own meaning; a setting is read by
whichever package it configures.

- `store.py` — the registry, its defaults and its rails
- `budget.py` — what is left of today's metered budget, for a caller about to open a billable client
- `surface.py` — every setting classified once: a control, a Limits row or an internal with its reason
- `bounds.py` — the Limits page's rows (`GET /policy`), derived from `surface.py`'s limits
- `modelroles.py` — the Models page's chat, reader and utility roles, each read off its lever; utility is read-only
- `selfmanage.py` — OpenAssist changing OpenAssist: the four operations an agent's settings write is, and the one line they must not cross
  (a lever that widens spend pauses for the tap; `DENIED` is out of reach)

**Tests:** `tests/settings/test_settings.py`; `tests/settings/test_parity.py` holds every lever, policy leaf and `OPENASSIST_*` name to one row of `surface.py`.

**Longer narrative:** none dedicated.
