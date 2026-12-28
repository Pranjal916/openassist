# core.proposals

What the machine has to say about its own work: proposals and reports. An agent's settings write
(self-management) is `core/settings/selfmanage.py`.
Does not apply an accepted proposal — that is the caller the proposal names, one layer up.

- `proposals.py` — the proposals queue a run can file and the owner accepts or declines
- `inbox.py` — a proposal in the owner's plain words (`GET /proposals`: what was noticed, what accepting it does)
- `reports.py` — the findings a run writes up

**Tests:** `tests/proposals/test_proposals.py`, `tests/proposals/test_selfmanage.py` (of `core/settings/selfmanage.py`), `tests/proposals/test_reports.py`,
`tests/surfaces/test_needs_you_contract.py`.

**Longer narrative:** none dedicated.
