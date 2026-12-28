"""The MCP registry's record of one server, and its listing searched by name, read through the edge.

The console reaches no host itself: as the `plugin-install` job it asks the sentinel to perform one `registry_get`
or `registry_search`, admitted only for the registry's host and each row's path shape. The answer is data: a
non-200, a cut or oversized body, or anything not a JSON object is `Unavailable`; a record's 404 is "no such server".
"""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import Callable, Mapping
from types import MappingProxyType
from typing import Any

from core.plugins.adapters.sentinel import PRINCIPAL
from core.plugins.domain import paste, registry
from core.plugins.domain.image import ImageKind
from core.plugins.ports import Unavailable
from core.security import capability, gateway_client, turn
from core.types import MEMORY_NS

__all__ = ["BODY_MAX", "EdgeRegistry", "LATEST_TOOLS", "SEARCH_BODY_MAX", "SEARCH_TOOL", "TOOL", "TRACE_PREFIX"]

#: The sentinel's name for the read (`config/policy.json` `tool_hosts` and the install job's `outbound`, `gateway/internal/effects/table.go`).
TOOL = "registry_get"
#: The sentinel's name for the search, on the same job's second row.
SEARCH_TOOL = "registry_search"
#: The package registries' reads of a package's latest version, for a pasted line that names none (the job's last two rows).
LATEST_TOOLS = MappingProxyType({ImageKind.NPM: "npm_get", ImageKind.PYPI: "pypi_get"})
TRACE_PREFIX = "plugin-resolve:"
#: A server record is a page of JSON; the edge's own cap is far above it.
BODY_MAX = 256 * 1024
#: A search's page holds `registry.SEARCH_LIMIT` records, about a kilobyte each.
SEARCH_BODY_MAX = 1024 * 1024
_JSON = re.compile(r"application/(?:[a-z0-9.+-]+\+)?json\s*(?:;.*)?", re.IGNORECASE)


class EdgeRegistry:
    def __init__(self, begin: Callable[..., str] = turn.begin_turn, end: Callable[[str], None] = turn.end_turn,
                 execute: Callable[..., Any] = gateway_client.execute) -> None:
        self._begin, self._end, self._execute = begin, end, execute

    def record(self, name: str) -> Mapping[str, Any] | None:
        return self._read(TOOL, registry.record_url(name), BODY_MAX, "a record", missing_is_none=True)

    def search(self, term: str) -> Mapping[str, Any]:
        found = self._read(SEARCH_TOOL, registry.search_url(term), SEARCH_BODY_MAX, "a list of servers", missing_is_none=False)
        assert found is not None
        return found

    def latest(self, line: paste.Line) -> str:
        """The version `line`'s package registry calls latest, or `ResolveError`; `Unavailable` when it cannot be asked."""
        found = self._read(LATEST_TOOLS[line.kind], paste.latest_url(line), SEARCH_BODY_MAX, "a package's record", missing_is_none=True)
        return paste.latest_of(line, found)

    def _read(self, tool: str, url: str, cap: int, shape: str, *, missing_is_none: bool) -> Mapping[str, Any] | None:
        trace = TRACE_PREFIX + uuid.uuid4().hex
        try:
            held = self._begin(trace, job=PRINCIPAL)
        except turn.MintRefused as exc:
            raise Unavailable(f"The registry could not be asked: {exc}") from None
        if not held:
            raise Unavailable("The registry could not be asked: this console holds no sentinel bearer.")
        try:
            with capability.use(held):
                run = self._execute(trace_id=trace, span_id=uuid.uuid4().hex, ns=MEMORY_NS, tool=tool, tool_input={"url": url, "method": "GET"},
                                    declared_tools=[tool], unattended=True)
        finally:
            self._end(trace)
        if not run.ran:
            raise Unavailable(f"The registry could not be asked: the sentinel did not perform the read ({run.decision.rule or run.not_run}).")
        if run.status == 404 and missing_is_none:
            return None
        if run.status != 200 or run.dropped or run.timed_out or len(run.body) > cap:
            raise Unavailable(f"The registry did not answer with {shape} (status {run.status}).")
        if not _JSON.fullmatch(run.content_type.strip()):
            raise Unavailable("The registry's answer is not JSON.")
        try:
            body = json.loads(run.body)
        except (ValueError, RecursionError):
            raise Unavailable("The registry's answer is not JSON.") from None
        if not isinstance(body, dict):
            raise Unavailable(f"The registry's answer is not {shape}.")
        return body
