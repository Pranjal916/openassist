"""The checked list names each typed token once."""

from __future__ import annotations

from collections import defaultdict
from pathlib import Path

from core.plugins.adapters import checked
from core.plugins.domain.secret import SecretKind

LIST = Path(__file__).resolve().parents[2] / "config" / "plugins" / "checked"


def test_no_two_entries_of_the_shipped_list_declare_one_typed_token():
    users: dict[str, list[str]] = defaultdict(list)
    for name, listed in checked.load(LIST).items():
        for server in listed.entry.block.servers:
            for row in server.secrets:
                if row.kind is SecretKind.TOKEN:
                    users[row.name].append(name)
    assert {secret: who for secret, who in users.items() if len(who) > 1} == {}
    assert users, "the scanner found no token at all"
