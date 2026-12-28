"""The patterns of a spec's text fields, the schema's own (`contracts/workload-spec.schema.json`): without its `^` and `$`, and each pinned to its schema twin by
`tests/contract/test_workload_spec_schema.py`. `workload_spec` re-exports them."""

from __future__ import annotations

from core.plugins.domain.describe import SUMMARY_MAX
from core.workload.spec import NAME, SECRET_NAME
from core.workload.fetch import URL as FETCH_URL

__all__ = ["ARGUMENT", "DIGEST", "HOST", "LINE", "ORIGIN", "REF", "REGISTRY_NAME", "SECRET", "SUMMARY", "TOOL", "TOOL_PIN", "URL_CLASS", "VERSION"]

VERSION = r"[0-9]+(\.[0-9]+){0,5}"
DIGEST = r"[0-9a-f]{64}"
TOOL = r"[a-z][a-z0-9_.-]{0,63}"
#: A pin names a tool as the server advertises it, which may be wider than a spec's tool name.
TOOL_PIN = r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}"
ARGUMENT = r"[A-Za-z_][A-Za-z0-9_.-]{0,63}"
HOST = r"[a-z0-9]([a-z0-9.-]{0,251}[a-z0-9])?"
SECRET = SECRET_NAME.pattern    # the rooms' own: one home for the grammar
URL_CLASS = r"[a-z][a-z-]{0,31}"
REF = r"[a-z0-9][a-z0-9:._-]{0,63}"
#: A server of the official registry by its exact name, `namespace/name`, each side starting with a letter or digit so that no part of it is a dot
#: segment; `domain.registry.NAME` is this.
REGISTRY_NAME = r"(?=.{3,200}$)[A-Za-z0-9][A-Za-z0-9.-]*/[A-Za-z0-9][A-Za-z0-9._-]*"
#: A package by the URL its tarball is read at and the sha256 it was pinned by (`domain.tarball`, the broker's fetch `domain.fetch`).
PACKAGE = rf"{FETCH_URL}#sha256=[0-9a-f]{{64}}"
#: One character of a line shown to the owner: no control, line or paragraph separator.
LINE = r"[^\u0000-\u001f\u007f-\u009f\u2028\u2029]"
#: Where a plugin of the store came from: a plugin of the checked list by its name, a server of the registry by its own, a package, or a pasted line.
ORIGIN = rf"(?:checked:{NAME}|registry:{REGISTRY_NAME}|package:{PACKAGE}|line:{LINE}{{1,500}})"
#: A plugin's one line: 1 to `describe.SUMMARY_MAX` characters of `LINE`.
SUMMARY = rf"{LINE}{{1,{SUMMARY_MAX}}}"
