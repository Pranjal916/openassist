"""Walls for the Approvals page's standing grants: the decide tap is the only thing that mints a
grant, the page's two routes can only read and take away, and the class levers only narrow.
"""

from __future__ import annotations

import re

from core.settings import store
from tests import tree

GATEWAY = tree.ROOT / "gateway"


def _go_sources() -> list:
    return [p for p in GATEWAY.rglob("*.go") if not p.name.endswith("_test.go")]


def test_the_only_callers_of_grant_for_run_are_the_spend_of_a_tap():
    """Three writes, all in `spendTap`: the task grant for the call's fingerprint (a `run` or `mark` tap), the grant on a private mark (a `mark` tap only, which the console gives a private-data card alone), and the "Allow for this chat" grants a `chat` or `chat-prefix` tap writes on what the chain itself reached (classgrants.go)."""
    calls = []
    for path in _go_sources():
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            code = line.split("//", 1)[0]
            if re.search(r"\bgrantForRun\(", code) and not code.lstrip().startswith("func "):
                calls.append((path.relative_to(tree.ROOT).as_posix(), n, code.strip()))
    spent = [
        "grantForRun(trace, what, t.lasts, t.shown, t.id)",
        "grantForRun(m.key, m.what, m.lasts, m.shown, t.id)",
        "grantForRun(c.key, c.what, c.lasts, c.shown, t.id)",
    ]
    assert [(p, c) for p, _, c in calls] == [("gateway/internal/policy/approvals.go", c) for c in spent], calls
    spend = (GATEWAY / "internal/policy/approvals.go").read_text(encoding="utf-8")
    body = spend[spend.index("func spendTap("):spend.index("func alreadyGrantedForRun(")]
    for call in spent:
        assert call in body, f"{call} moved out of spendTap"
    # Both come after the spend is written: a tap that was refused (spent, unreadable ledger) mints nothing.
    assert body.index("recordSpentLocked(t.id)") < min(body.index(call) for call in spent)


def test_the_grant_routes_only_list_and_take_away():
    routes = (GATEWAY / "internal/server/grants.go").read_text(encoding="utf-8")
    assert "grantForRun" not in routes and "runGrants[" not in routes
    for reads_or_takes in ("policy.LiveGrants()", "policy.RevokeGrantKept(", "policy.ReleaseRunGrants("):
        assert reads_or_takes in routes, f"the grant routes no longer call {reads_or_takes}"
    listing = (GATEWAY / "internal/policy/grantlist.go").read_text(encoding="utf-8")
    assert "runGrants[" not in listing.replace("delete(runGrants", ""), "the list writes no grant"


def test_core_names_no_gateway_grant_route_but_list_release_and_revoke():
    named = set()
    for path in (tree.ROOT / "core").rglob("*.py"):
        named |= set(re.findall(r'"(/grants[^"]*)"', path.read_text(encoding="utf-8")))
    assert named == {"/grants", "/grants/release", "/grants/revoke"}, named
    writes = [p.relative_to(tree.ROOT).as_posix() for p in (tree.ROOT / "core").rglob("*.py")
              if re.search(r"INSERT\s+INTO\s+grants\b", p.read_text(encoding="utf-8"), re.I)]
    assert writes == [], f"the n4 grants table gained a writer: {writes}"


def test_the_class_levers_never_offer_allow_where_the_file_does_not():
    levers = {k: v for k, v in store.registry().items() if k.startswith("ask.")}
    assert set(levers) == {"ask.read", "ask.write", "ask.send", "ask.spend", "ask.shell", "ask.private", "ask.unattended"}
    for hard in ("ask.send", "ask.shell"):
        assert "allow" not in levers[hard].choices, f"{hard} offers allow: a hard line widened"
    for key, lever in levers.items():
        assert lever.default in lever.choices and set(lever.choices) <= {"ask", "allow", "deny", "park"}
        assert ("allow" in lever.choices) == (lever.default == "allow"), (
            f"{key} offers allow though the file's own value is {lever.default!r}")
