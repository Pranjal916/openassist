"""One definition of where a bearer lives, reachable without the whole HTTP surface."""
from __future__ import annotations

import ast
from pathlib import Path

from core.security import api_token


def test_the_custody_names_have_one_definition():
    """The move is a re-export, not a copy."""
    from core.api import v1 as apiv1
    from core.api.v1 import _base

    assert _base.CORE_MOUNT is api_token.CORE_MOUNT
    assert _base.TOKEN_ENTRY is api_token.TOKEN_ENTRY
    assert _base.token_for is api_token.token_for
    # The package re-exports it too: `core.api.v1.token_for` is what five call sites and one
    # docstring still name, and the move must not have quietly changed that spelling.
    assert apiv1.token_for is api_token.token_for


def test_the_custody_module_imports_nothing_but_the_data_root():
    """The leaf property, asserted structurally rather than promised in a docstring."""
    tree = ast.parse(Path(api_token.__file__).read_text(encoding="utf-8"))
    at_module_level = [node for node in tree.body
                       if isinstance(node, (ast.Import, ast.ImportFrom))]
    reached: set[str] = set()
    for node in at_module_level:
        if isinstance(node, ast.ImportFrom):
            for alias in node.names:
                reached.add(f"{node.module}.{alias.name}" if node.module else alias.name)
        else:
            reached |= {alias.name for alias in node.names}

    product = {name for name in reached if name.split(".")[0] == "core"}
    assert product <= {"core.datadir"}, (
        f"core/security/api_token.py imports {sorted(product - {'core.datadir'})} at module "
        f"level. It is a leaf on purpose — the release path and the tool router both reach "
        f"it, and an import here is an import in both of them.")


def test_token_for_reads_the_pre_vault_file_of_another_instance(tmp_path):
    """The fallback that keeps a smoke test honest on a not-yet-restarted instance."""
    other = tmp_path / "other"
    other.mkdir()
    (other / "api_token").write_text("s3cret-from-the-legacy-file\n", encoding="utf-8")

    assert api_token.token_for(other) == "s3cret-from-the-legacy-file"


def test_token_for_is_empty_rather_than_raising_when_there_is_nothing_to_read(tmp_path):
    """"Never raises" is the contract a cross-instance check depends on to tell its three outcomes apart."""
    assert api_token.token_for(tmp_path / "an-instance-that-does-not-exist") == ""


class _VaultThatRaises:
    def get(self, mount, path):
        raise RuntimeError("the vault would not open")


def test_a_vault_that_raises_is_a_refusal_not_a_legacy_file_fallback(tmp_path, monkeypatch, caplog):
    """The vault FAILED is not the vault ANSWERED "absent"."""
    (tmp_path / "api_token").write_text("stale-legacy-bearer\n", encoding="utf-8")
    monkeypatch.setattr(api_token, "vault_store", lambda data_root=None: _VaultThatRaises())

    with caplog.at_level("ERROR", logger=api_token.__name__):
        token, refusal = api_token.token_state(tmp_path)

    assert token == ""
    assert "vault" in refusal and "stale-legacy-bearer" not in refusal
    assert any(r.exc_info and "would not open" in str(r.exc_info[1]) for r in caplog.records)
    assert api_token.token_for(tmp_path) == ""


def test_an_absent_vault_entry_still_falls_back_to_the_legacy_file(tmp_path):
    (tmp_path / "api_token").write_text("legacy-bearer\n", encoding="utf-8")
    assert api_token.token_state(tmp_path) == ("legacy-bearer", "")
