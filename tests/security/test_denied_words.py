"""A run the owner's No closed says so in words the chat page recognises:
`frontend/src/surfaces/chat/failed.ts` draws it as "You declined this" with no Retry, except
where the words themselves offer asking again (a denied cloud ask, answered on this machine). The
page reads the server's sentence, so the two are held together here.
"""

from __future__ import annotations

import re
from pathlib import Path

from core.security import approvals  # noqa: F401  (the façade first: approval_card and approval_decide import each other)
from core.security import approval_decide

FAILED_TS = Path(__file__).resolve().parents[2] / "frontend" / "src" / "surfaces" / "chat" / "failed.ts"


def _constant(name: str) -> str:
    found = re.search(rf'export const {name} = "([^"]+)";', FAILED_TS.read_text(encoding="utf-8"))
    assert found, f"failed.ts no longer declares {name} in the shape this test reads"
    return found.group(1)


def test_the_page_knows_the_words_a_denied_run_closes_with():
    assert _constant("DENIED") == approval_decide.DENIED_SAYS


def test_the_page_offers_asking_again_only_where_the_denial_says_it_works():
    ask_again = _constant("ASK_AGAIN")
    assert ask_again in approval_decide.denied_says("cloud-ask-needs-grant")
    assert ask_again in approval_decide.denied_says(approval_decide.audit_mod.SENSITIVE_ASK_RULE)
    assert ask_again not in approval_decide.denied_says("irreversible-action")
    assert approval_decide.denied_says("irreversible-action").startswith(approval_decide.DENIED_SAYS)
    assert approval_decide.denied_says("cloud-ask-needs-grant").startswith(approval_decide.DENIED_SAYS)
