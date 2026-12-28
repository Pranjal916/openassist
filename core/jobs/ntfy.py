"""The outbound post of the chain check, the analyst and the test: decided and audited by the sentinel.

No egress policy lives here. `ntfy.topic` (Settings > Notifications) names the topic; the job, as
`job:<name>`, calls `gateway_client.authorize` for the exact URL (tool `ntfy_post`), the sentinel decides
and audits, and only an allow is sent. A deny is `failed: refused by the sentinel: <rule>`.

The URL is `https://<tool_hosts.ntfy_post>` from the owner's policy, so no setting names another host. The
topic is checked against the policy's cap and a plain-name pattern before the ask. SECURITY: the send uses
an explicitly empty proxy map, since a proxy variable is an undeclared second destination.
"""

from __future__ import annotations

import re
import sqlite3
import urllib.request
from collections.abc import Callable

from core.security import gateway_client
from core.security import rails as rails_mod
from core.settings import store as settings_mod
from core.types import MEMORY_NS, new_id

__all__ = ["TOPIC_KEY", "TOOL", "TEST_LINE", "Refused", "BadTarget", "declared_host", "target", "post",
           "send_test"]

TOPIC_KEY = "ntfy.topic"
TOOL = "ntfy_post"
#: The test post's whole text: fixed, so it carries nothing the box read.
TEST_LINE = "OpenAssist test: this topic reaches your phone."
ALERT_BOUND = "verify_chain_alert_secs_max"
TOPIC_BOUND = "verify_chain_topic_chars_max"
_TOPIC_RE = re.compile(r"[A-Za-z0-9_-]+")
_NO_PROXY_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


class Refused(RuntimeError):
    """The sentinel did not allow this post."""


class BadTarget(ValueError):
    """The configured URL or topic is not one this build will send to."""


def declared_host() -> str:
    """The host the owner's policy declares for the alert, or ''."""
    hosts = rails_mod.effective()[0].get("tool_hosts") or {}
    return str(hosts.get(TOOL) or "")


def target(conn: sqlite3.Connection | None, host: str | None = None) -> tuple[str, str] | None:
    """`(url, topic)` when a topic is set, else None (unset means no alert). Raises `BadTarget`
    for a topic the policy's cap or the name pattern refuses, or no declared host."""
    topic = str(settings_mod.get(conn, TOPIC_KEY) or "").strip()
    if not topic:
        return None
    cap = rails_mod.agent_optional_positive_int(TOPIC_BOUND)
    if cap is None:
        raise BadTarget(f"agent.{TOPIC_BOUND} is not in the policy file")
    return check_target(topic, declared_host() if host is None else host, cap)


def check_target(topic: str, host: str, topic_max: int) -> tuple[str, str]:
    if not host:
        raise BadTarget(f"no ntfy host: tool_hosts.{TOOL} in the policy file names none")
    if not _TOPIC_RE.fullmatch(topic) or len(topic) > topic_max:
        raise BadTarget(f"the ntfy topic must be 1 to {topic_max} letters, digits, '-' or '_' "
                        f"(agent.{TOPIC_BOUND} in the policy file)")
    return f"https://{host}", topic


def post(url: str, topic: str, text: str, *, trace_id: str, timeout_s: float, opener=None,
         authorize: Callable | None = None, priority: int | None = None, title: str | None = None) -> None:
    """Ask the sentinel about `POST <url>/<topic>`, then send. Raises `Refused` on anything but
    an allow, before any byte leaves. `priority` (1 to 5) and `title` are headers on the same post."""
    full = f"{url}/{topic}"
    decision = (authorize or gateway_client.authorize)(trace_id=trace_id or new_id(), span_id=new_id(), ns=MEMORY_NS, tool=TOOL,
                         tool_input={"url": full, "method": "POST", "topic": topic},
                         declared_tools=[TOOL], unattended=True)
    if not decision.allowed:
        raise Refused(f"refused by the sentinel: {decision.rule or decision.reason}")
    headers = {"Content-Type": "text/plain; charset=utf-8", "Title": title or "OpenAssist audit chain"}
    if priority is not None:
        headers["Priority"] = str(priority)
    request = urllib.request.Request(full, data=text.encode("utf-8"), method="POST", headers=headers)
    with (opener or _NO_PROXY_OPENER.open)(request, timeout=timeout_s) as response:
        response.read()


def send_test(conn: sqlite3.Connection, trace_id: str, *, send: Callable | None = None) -> str:
    """The test post: `TEST_LINE` to the set topic, asked first like every alert. Raises `LookupError`
    with no topic set, `BadTarget` or `Refused` before any byte leaves."""
    where = target(conn)
    if where is None:
        raise LookupError("no ntfy topic is set")
    (send or post)(where[0], where[1], TEST_LINE, trace_id=trace_id, title="OpenAssist test",
                   timeout_s=float(rails_mod.agent_required_positive_int(ALERT_BOUND)))
    return f"test sent to {where[1]}"
