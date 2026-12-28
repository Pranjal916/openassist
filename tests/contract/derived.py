"""Schema patterns that say a parser's procedural rule, each built here from the parser's own
constants.
"""

from __future__ import annotations

import re

from core.plugins.domain.image import PACKAGE_REGISTRIES
from core.workload import egress, layout
from core.workload.spec import SECRETS_DIR

#: What a schema's string may hold in a line the parser reads with `str.isprintable` and `str.strip`: no C0 or C1 control, and none of the
#: invisible or reordering marks (no-break and zero-width spaces, the soft hyphen, the bidi marks and embeddings, the line and paragraph
#: separators, the BOM). Each is a character `isprintable` refuses, so the schema refuses nothing the parser takes; `tests/contract/
#: test_space_schema.py` checks every BMP character. Other Unicode classes the parser refuses stay the parser's.
_UNPRINTED = r"\x00-\x1f\x7f-\x9f\xa0\xad  ​-‏‪-‮⁠-⁩﻿"
PRINTED_LINE = rf"^[^{_UNPRINTED}\x20](?:[^{_UNPRINTED}]*[^{_UNPRINTED}\x20])?$"


def _label() -> str:
    return egress.LABEL.pattern


def _last_label() -> str:
    """The last label, as `egress.problem` holds it: a label with a letter in it that a URL parser does not read as a number."""
    return rf"(?!(?:{egress.NUMBER.pattern})$)(?=[a-z0-9-]*[a-z]){_label()}"


def acl_host() -> str:
    """A host a package's `hosts` may name (`egress.problem`): exact labels, at least two, ending in a public top-level name."""
    private = "|".join(egress.PRIVATE_TLDS)
    return rf"^(?=[a-z0-9.-]{{1,253}}$)(?:{_label()}\.)+(?!(?:{private})$){_last_label()}$"


def lan_host() -> str:
    """A host on the owner's network (`lan._host`): `egress.problem` without the private-name rule, and never `localhost`."""
    return rf"^(?=[a-z0-9.-]{{1,253}}$)(?!(?:[a-z0-9.-]*\.)?localhost$)(?:{_label()}\.)*{_last_label()}$"


def any_case(names: frozenset[str]) -> str:
    """One of `names` in any case (`egress.proxy_owned`), spelt without a case flag, which ECMA patterns in JSON Schema do not take."""
    spelt = sorted({"".join(f"[{c.upper()}{c.lower()}]" if c.isalpha() else re.escape(c) for c in name.upper()) for name in names})
    return "^(?:" + "|".join(spelt) + ")$"


def only_placeholders(fields: frozenset[str]) -> str:
    """Text whose every `{{` opens one of `fields` (`layout.FIELDS` names a kind's)."""
    named = "|".join(sorted(fields))
    return rf"^(?:[^{{]|\{{(?!\{{)|\{{\{{(?:{named})\}}\}})*$"


def package_secret_path() -> str:
    """Where a package's token may be written (`layout._check_path`): under one of the two directories, a plain path (`posixpath.normpath`
    leaves it as it is: no `.` or `..` segment, no empty one, no trailing `/`), and in `layout.PATH`'s characters but the braces, since only an
    `oauth` row has the one placeholder a path may hold."""
    roots = "|".join(re.escape(root.lstrip("/")) for root in (SECRETS_DIR, layout.TMP_DIR))
    return rf"^/(?:{roots})(?:/(?!\.\.?(?:/|$))[A-Za-z0-9._-]+)+$"


#: A folder slot's path (`slots.check`): plain (`posixpath.normpath` leaves it as it is) and not `/`, so one segment at least. POSIX keeps a
#: path's two leading slashes, and so does `normpath`: `//` and `//a` are plain to it, and the pattern takes them too.
SLOT_PATH = r"^(?://|/?(?:/(?!\.\.?(?:/|$))[^/]+)+)$"


def package_registry() -> str:
    """An `oci` ref a package may name (`image.registry_of`): no registry, so Docker Hub, or one of `PACKAGE_REGISTRIES`."""
    named = "|".join(re.escape(registry) for registry in PACKAGE_REGISTRIES)
    # The first component is a registry only when a path follows it and it has a dot or is `localhost`.
    return rf"^(?:[^/]+|(?:{named}|(?!localhost/)[^./]+)/[a-z0-9._/-]*)$"


EVERY_RANGE = r"^(?:(?:[5-9]|[1-9][0-9]{1,2})m|(?:[1-9]|1[0-9]|2[0-4])h)$"
