"""The product's own credential custody: what the store guarantees, driven rather than asserted."""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import multiprocessing
import os
import stat
from pathlib import Path

import pytest

from core.security import vault
from core.security import vault_audit
from hostd import secrets as secrets_mod

#: Distinctive on purpose: every "did this leak" assertion below greps for THIS string, so a
#: leak shows up as itself rather than as a diff nobody reads.
SECRET = "1//0gRefreshTokenThatMustNeverAppearOnDisk-ZZZ"
BUNDLE = {"refresh_token": SECRET, "scopes": ["gmail.readonly"], "account": "ACCOUNT-LABEL-PLACEHOLDER"}


@pytest.fixture
def store(tmp_path, monkeypatch):
    """A real store on a real temp filesystem — no fakes."""
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("OPENASSIST_VAULT_PASSPHRASE", raising=False)
    return vault.LocalEncryptedStore()


def entry_file(tmp_path, mount="connectors", path="gmail"):
    return tmp_path / "vault" / mount / f"{path}.json"


# ------------------------------------------------------------------ the round trip


def test_a_secret_goes_in_and_comes_back_out_unchanged(store):
    meta = store.put("connectors", "gmail", BUNDLE)
    assert meta["version"] == 1 and meta["deleted"] is False
    assert store.get("connectors", "gmail") == BUNDLE
    assert store.list("connectors") == ("gmail",)


def test_writing_again_is_a_new_version_and_keeps_the_creation_time(store):
    """Kv-v2's shape, and the half of it that is load-bearing here."""
    first = store.put("connectors", "gmail", BUNDLE)
    second = store.put("connectors", "gmail", {**BUNDLE, "refresh_token": "1//second"})
    assert second["version"] == 2
    assert second["created_time"] == first["created_time"]
    assert store.get("connectors", "gmail")["refresh_token"] == "1//second"


# --------------------------------------------------------------- nothing on disk


def test_the_file_on_disk_carries_no_part_of_the_secret(store, tmp_path):
    """The property the whole module exists for, checked the crude way on purpose."""
    store.put("connectors", "gmail", BUNDLE)
    raw = entry_file(tmp_path).read_bytes()
    assert SECRET.encode() not in raw
    assert b"refresh_token" not in raw, "even the FIELD NAMES are inside the envelope"
    assert b"ACCOUNT-LABEL-PLACEHOLDER" not in raw, "the account is part of the credential, not a label."
    # ...and the envelope really is an envelope, so the test above is not passing because
    # nothing was written at all.
    record = json.loads(raw.decode())
    assert record["data"]["alg"] == "AES-256-GCM"
    assert len(base64.b64decode(record["data"]["nonce"])) == vault.NONCE_BYTES


def test_two_writes_of_the_same_value_do_not_produce_the_same_ciphertext(store, tmp_path):
    store.put("connectors", "gmail", BUNDLE)
    first = json.loads(entry_file(tmp_path).read_text())["data"]
    store.put("connectors", "gmail", BUNDLE)
    second = json.loads(entry_file(tmp_path).read_text())["data"]
    assert first["nonce"] != second["nonce"]
    assert first["ct"] != second["ct"]


def test_the_master_key_is_0600_and_lives_outside_the_store(store, tmp_path):
    """If the key sat inside `vault/`, every copy of the vault directory would carry the key that opens it and the encryption would be decoration."""
    store.put("connectors", "gmail", BUNDLE)
    key = vault.key_path()
    assert key.exists()
    assert stat.S_IMODE(key.stat().st_mode) == 0o600
    assert vault.vault_root() not in key.parents, "the master key is inside the directory it protects"
    assert len(key.read_bytes()) == 32


# ------------------------------------------------------------- refusing to guess


def test_a_file_that_was_edited_does_not_open(store, tmp_path):
    store.put("connectors", "gmail", BUNDLE)
    path = entry_file(tmp_path)
    record = json.loads(path.read_text())
    flipped = bytearray(base64.b64decode(record["data"]["ct"]))
    flipped[0] ^= 0x01
    record["data"]["ct"] = base64.b64encode(bytes(flipped)).decode()
    path.write_text(json.dumps(record))

    with pytest.raises(vault.VaultError, match="did not authenticate"):
        store.get("connectors", "gmail")


def test_an_entry_moved_to_another_mount_does_not_open(store, tmp_path):
    store.put("connectors", "gmail", BUNDLE)
    moved = tmp_path / "vault" / "core" / "gmail.json"
    moved.parent.mkdir(parents=True, exist_ok=True)
    moved.write_text(entry_file(tmp_path).read_text())

    with pytest.raises(vault.VaultError, match="did not authenticate"):
        store.get("core", "gmail")


def test_an_envelope_version_this_build_does_not_know_is_refused(store, tmp_path):
    store.put("connectors", "gmail", BUNDLE)
    path = entry_file(tmp_path)
    record = json.loads(path.read_text())
    record["data"]["v"] = vault.ENVELOPE_VERSION + 1
    path.write_text(json.dumps(record))

    with pytest.raises(vault.VaultError, match="envelope version"):
        store.get("connectors", "gmail")


def test_a_key_that_is_not_a_key_is_refused_rather_than_used(store, tmp_path):
    """A truncated key file would decrypt everything to nothing, and the store would read as 'no credentials are configured'."""
    store.put("connectors", "gmail", BUNDLE)
    vault.key_path().write_bytes(b"short")
    with pytest.raises(vault.VaultError, match="a master key is 32"):
        store.get("connectors", "gmail")


@pytest.mark.parametrize("bad", ["../etc", "a/b", "", ".hidden", "with space"])
def test_a_name_that_could_become_a_path_is_refused(store, bad):
    """These strings become filesystem paths inside a directory holding credentials."""
    with pytest.raises(vault.VaultError):
        store.put(bad, "gmail", BUNDLE)
    with pytest.raises(vault.VaultError):
        store.put("connectors", bad, BUNDLE)


# ------------------------------------------------------------------ what may be told


def test_status_cannot_reach_a_value_by_any_route(store):
    """`status` is what every surface is allowed to know, so this checks the whole answer rather than a field list."""
    store.put("connectors", "gmail", BUNDLE)
    answer = store.status("connectors", "gmail")
    rendered = json.dumps(answer)
    assert SECRET not in rendered and "refresh_token" not in rendered
    assert SECRET[:8] not in rendered, "not even a prefix — that is how a 'safe' preview starts"
    assert answer["present"] is True and answer["version"] == 1
    assert answer["custodian"] == "local-encrypted"
    assert set(answer) == {"present", "custodian", "created_time", "updated_time",
                           "version", "deleted"}, (
        f"status grew a field: {sorted(set(answer) - {'present', 'custodian', 'created_time', 'updated_time', 'version', 'deleted'})}. "
        "This answer is served to every surface that asks about a credential, so what it may "
        "carry is a list somebody edits on purpose — never something that arrives by "
        "spreading a record into it")


def test_status_tells_absent_from_revoked(store):
    """The distinction that answers 'why did the nightly job stop'."""
    never = store.status("connectors", "calendar")
    assert never == {"present": False, "custodian": "local-encrypted"}

    store.put("connectors", "gmail", BUNDLE)
    assert store.delete("connectors", "gmail") is True
    revoked = store.status("connectors", "gmail")
    assert revoked["present"] is False
    assert revoked["deleted"] is True and revoked["deleted_time"]
    assert revoked["created_time"], "when it WAS set up survives the revoke"


def test_delete_removes_the_secret_and_keeps_the_fact(store, tmp_path):
    store.put("connectors", "gmail", BUNDLE)
    store.delete("connectors", "gmail")
    raw = entry_file(tmp_path).read_bytes()
    assert SECRET.encode() not in raw
    assert b'"ct"' not in raw, "the ciphertext itself is gone, not merely flagged"
    assert b'"created_time"' in raw
    assert store.get("connectors", "gmail") is None
    assert store.delete("connectors", "gmail") is False, "deleting twice is not an error"


# -------------------------------------------------------------------- the store


def test_there_is_one_store_and_it_is_this_product_s_own():
    """The seam had two implementations and now has one, and this is the pin on that."""
    import inspect

    assert secrets_mod.provider().name == "local-encrypted"
    # The function body, not the file: the file's prose names the removed branch.
    body = inspect.getsource(secrets_mod.provider)
    assert "environ" not in body and "if " not in body, (
        "`provider()` chooses again: which store holds a credential is no longer a setting, "
        "and a store chosen by a variable is a store that can be chosen wrongly on the one "
        "machine that matters")


def test_the_store_satisfies_the_protocol():
    """`SecretProvider` is runtime-checkable so this is a real check rather than a type hint nothing reads."""
    assert isinstance(vault.LocalEncryptedStore(), vault.SecretProvider)
    assert isinstance(secrets_mod.provider(), vault.SecretProvider)


def test_core_cannot_import_hostd_from_the_store_it_shares():
    import ast
    from pathlib import Path

    tree = ast.parse((Path(__file__).resolve().parents[2] / "core" / "security" / "vault.py")
                     .read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        named = ([a.name for a in node.names] if isinstance(node, ast.Import)
                 else [node.module or ""] if isinstance(node, ast.ImportFrom) else [])
        assert not any(n.split(".")[0] == "hostd" for n in named), (
            f"core/security/vault.py imports hostd at line {node.lineno}; the mechanism is "
            f"shared, the credential boundary is not")


def test_a_passphrase_means_no_key_file_is_written(tmp_path, monkeypatch):
    """The custody the owner can opt into, and the cost it carries, both driven."""
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_VAULT_PASSPHRASE", "a passphrase the owner chose")
    store = vault.LocalEncryptedStore()
    store.put("connectors", "gmail", BUNDLE)
    assert store.get("connectors", "gmail") == BUNDLE
    assert not vault.key_path().exists(), "a passphrase store must leave no key file"

    # ...and the same vault does not open without it, which is the property being bought.
    monkeypatch.delenv("OPENASSIST_VAULT_PASSPHRASE")
    with pytest.raises(vault.VaultError, match="did not authenticate"):
        vault.LocalEncryptedStore().get("connectors", "gmail")


# ------------------------------------------------------------------ the audit trail


def test_every_write_leaves_a_line_and_no_line_can_carry_a_value(store, monkeypatch, tmp_path):
    """Hard rule 4's fourth condition applied to credentials: a durable, readable trail."""
    import inspect

    monkeypatch.setenv("OPENASSIST_AUDIT_DIR", str(tmp_path / "audit"))
    store.put("connectors", "gmail", BUNDLE)
    store.put("connectors", "gmail", {**BUNDLE, "refresh_token": "1//second"})
    store.delete("connectors", "gmail")

    trail = vault.audit_trail()
    assert [row["action"] for row in trail] == ["put", "put", "delete"]
    assert [row["path"] for row in trail] == ["gmail"] * 3
    assert trail[1]["outcome"] == "version 2"
    assert SECRET not in vault.audit_path().read_text(encoding="utf-8")

    taken = set(inspect.signature(vault.audit).parameters)
    names = {"action", "mount", "path", "outcome", "by", "who", "because"}   # who asked, under what grant
    assert taken == names, (
        f"`vault.audit` grew a parameter: {sorted(taken - names)}. "
        "The only reliable way to keep a secret out of a log is for the logger to have "
        "nowhere to put one")


def test_a_read_leaves_a_row_naming_its_caller(store, monkeypatch, tmp_path):
    """`get`, `list` and `status` are custody events too, not just `put`/`delete`."""
    monkeypatch.setenv("OPENASSIST_AUDIT_DIR", str(tmp_path / "audit"))
    store.put("connectors", "gmail", BUNDLE)

    token = vault.caller.set("cell:POST /v1/chat")
    try:
        assert store.get("connectors", "gmail") == BUNDLE
        assert store.list("connectors") == ("gmail",)
        assert store.status("connectors", "gmail")["present"] is True
    finally:
        vault.caller.reset(token)

    trail = vault.audit_trail()
    reads = [row for row in trail if row["action"] in ("get", "list", "status")]
    assert [row["action"] for row in reads] == ["get", "list", "status"]
    assert all(row["by"] == "cell:POST /v1/chat" for row in reads)
    assert reads[0]["outcome"] == "ok"

    # A MISS IS STILL A ROW, and says so rather than looking like an unaudited read.
    assert store.get("connectors", "nothing-here") is None
    assert vault.audit_trail()[-1]["outcome"] == "missing"


def test_the_chain_links_every_line_and_names_where_an_edit_broke_it(store, monkeypatch, tmp_path):
    """The vault's own trail is chained exactly as the gateway's is."""
    monkeypatch.setenv("OPENASSIST_AUDIT_DIR", str(tmp_path / "audit"))
    store.put("connectors", "gmail", BUNDLE)
    store.put("connectors", "gmail", {**BUNDLE, "refresh_token": "1//second"})
    store.delete("connectors", "gmail")

    assert vault.audit_trail() == tuple(
        row for row in vault.audit_trail() if "break_at" not in row), "an intact chain names no break"

    lines = vault.audit_path().read_text(encoding="utf-8").splitlines()
    assert len(lines) == 3
    first = json.loads(lines[0])
    assert first["prev"] == vault.CHAIN_GENESIS
    second = json.loads(lines[1])
    assert second["prev"] == hashlib.sha256(lines[0].encode()).hexdigest()

    # TAMPER THE MIDDLE LINE, quietly, the way an edit on disk would.
    doctored = json.loads(lines[1])
    doctored["outcome"] = "version 99"
    lines[1] = json.dumps(doctored)
    vault.audit_path().write_text("\n".join(lines) + "\n", encoding="utf-8")

    trail = vault.audit_trail()
    broken = [row["break_at"] for row in trail if "break_at" in row]
    assert broken == [3], (
        f"the line AFTER the edit no longer names its parent's hash — got {trail}")


def test_an_unchained_file_is_continued_not_rewritten(store, monkeypatch, tmp_path):
    """Seeded from the tail, like the gateway's own `seedHash`."""
    monkeypatch.setenv("OPENASSIST_AUDIT_DIR", str(tmp_path / "audit"))
    legacy = json.dumps({"ts": "2020-01-01T00:00:00Z", "action": "put", "mount": "connectors",
                         "path": "gmail", "outcome": "version 1", "by": ""})
    vault.audit_path().parent.mkdir(parents=True, exist_ok=True)
    vault.audit_path().write_text(legacy + "\n", encoding="utf-8")

    store.put("connectors", "gmail", BUNDLE)

    lines = vault.audit_path().read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2
    assert json.loads(lines[1])["prev"] == hashlib.sha256(legacy.encode()).hexdigest()
    assert vault.audit_trail()[-1].get("break_at") is None, (
        "the shipped, unchained line must verify as history, not as a break")


def test_a_line_stripped_of_prev_after_the_chain_started_is_a_break(store, monkeypatch, tmp_path):
    """A line with no `prev` reads as history only before the first chained line."""
    monkeypatch.setenv("OPENASSIST_AUDIT_DIR", str(tmp_path / "audit"))
    store.put("connectors", "gmail", BUNDLE)
    store.put("connectors", "gmail", {**BUNDLE, "refresh_token": "1//second"})

    lines = vault.audit_path().read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2
    stripped = json.loads(lines[1])
    del stripped["prev"]
    lines[1] = json.dumps(stripped)
    vault.audit_path().write_text("\n".join(lines) + "\n", encoding="utf-8")

    trail = vault.audit_trail()
    broken = [row["break_at"] for row in trail if "break_at" in row]
    assert broken == [2], (
        f"a `prev`-less line arriving after the chain started must be named — got {trail}")


#: MODULE LEVEL, NOT NESTED — a `multiprocessing` "spawn" child imports its target by name,
#: so a closure defined inside the test it serves could not be pickled to reach the child.
def _alternate_write(audit_dir: str, mine, theirs, count: int, tag: str) -> None:
    """Runs in a child process: a fresh interpreter, so nothing this process ever cached survives into it."""
    os.environ["OPENASSIST_AUDIT_DIR"] = audit_dir
    from core.security import vault_audit as va

    for i in range(count):
        mine.wait(timeout=10)
        mine.clear()
        va.audit("get", "connectors", f"{tag}-{i}", outcome="ok")
        theirs.set()


def test_two_processes_appending_alternately_keep_one_clean_chain(tmp_path, monkeypatch):
    """The bug a per-process head cache has: process a writes, caching a's own line as the head."""
    audit_dir = str(tmp_path / "audit")
    monkeypatch.setenv("OPENASSIST_AUDIT_DIR", audit_dir)

    ctx = multiprocessing.get_context("spawn")
    turn_a, turn_b = ctx.Event(), ctx.Event()
    writer_a = ctx.Process(target=_alternate_write, args=(audit_dir, turn_a, turn_b, 3, "a"))
    writer_b = ctx.Process(target=_alternate_write, args=(audit_dir, turn_b, turn_a, 3, "b"))
    writer_a.start()
    writer_b.start()
    turn_a.set()                                             # kick off the first write
    writer_a.join(timeout=30)
    writer_b.join(timeout=30)
    assert writer_a.exitcode == 0, "writer a did not finish cleanly"
    assert writer_b.exitcode == 0, "writer b did not finish cleanly"

    trail = vault_audit.audit_trail(limit=100)
    assert len(trail) == 6, trail
    assert not any("break_at" in row for row in trail), (
        f"a per-process cache forked the chain between two independent writers — got {trail}")


def test_a_log_that_cannot_be_written_fails_the_call_closed(store, monkeypatch):
    """This reverses the old swallow: for a credential store, an unrecorded hand-over is the failure, not a second one next to it."""
    # A WORKING ENTRY FIRST, with the audit log still writable, so the `get` below proves
    # the read refuses too — rather than merely finding nothing to return.
    store.put("connectors", "gmail", BUNDLE)

    # Patched on `vault_audit`: `vault.py` re-exports the function object, so patching it there misses `audit()`.
    monkeypatch.setattr(vault_audit, "audit_path", lambda: Path("/nonexistent-root/vault.jsonl"))
    with pytest.raises(vault.VaultAuditUnavailable):
        store.put("connectors", "gmail", BUNDLE)
    with pytest.raises(vault.VaultAuditUnavailable):
        store.get("connectors", "gmail")


# ------------------------------------------------------- the surface over the store


def test_the_vault_command_cannot_print_a_secret_by_any_verb(tmp_path, monkeypatch, capsys):
    """`openassist vault` is the reason the vault is worth having, and it is also the one new place a credential could escape."""
    from core.cli.vault import _cmd_vault

    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_AUDIT_DIR", str(tmp_path / "audit"))
    monkeypatch.delenv("OPENASSIST_VAULT_BACKEND", raising=False)
    monkeypatch.delenv("OPENASSIST_VAULT_PASSPHRASE", raising=False)
    vault.LocalEncryptedStore().put("some.mount", "gmail", BUNDLE)

    for argv in (["status"], ["audit"], ["revoke", "some.mount", "gmail"]):
        args = argparse.Namespace(action=argv[0], target=argv[1:], limit=50, yes=False)
        _cmd_vault(args)
        printed = capsys.readouterr().out
        assert SECRET not in printed, f"`openassist vault {argv[0]}` printed the secret"
        assert SECRET[:10] not in printed, "not even a prefix"
        assert "refresh_token" not in printed, (
            f"`openassist vault {argv[0]}` named the fields a credential carries; the surface "
            f"answers whether and since when, never what")
        assert printed.strip(), f"`openassist vault {argv[0]}` printed nothing at all"


def test_revoking_pauses_and_shows_what_it_is_asking_about(tmp_path, monkeypatch, capsys):
    """Hard rule 5: an irreversible action pauses, and the pause shows the action."""
    from core.cli.vault import _cmd_vault

    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    store = vault.LocalEncryptedStore()
    store.put("some.mount", "gmail", BUNDLE)

    without = argparse.Namespace(action="revoke", target=["some.mount", "gmail"],
                                 limit=50, yes=False)
    assert _cmd_vault(without) == 1
    shown = capsys.readouterr().out
    assert "some.mount/gmail" in shown and "stops working" in shown
    assert store.get("some.mount", "gmail") == BUNDLE, "the pause must not have revoked it"

    confirmed = argparse.Namespace(action="revoke", target=["some.mount", "gmail"],
                                   limit=50, yes=True)
    assert _cmd_vault(confirmed) == 0
    assert store.get("some.mount", "gmail") is None
    assert store.status("some.mount", "gmail")["deleted"] is True, "the record survives"


def test_the_vault_command_names_no_mount_in_its_own_source():
    from pathlib import Path

    source = (Path(__file__).resolve().parents[2] / "core" / "cli" / "vault.py").read_text(
        encoding="utf-8")
    assert secrets_mod.CONNECTOR_MOUNT not in source
    assert "mounts()" in source, "the listing must come from the store's own directories"


def test_status_names_its_store_as_the_first_line(tmp_path, monkeypatch, capsys):
    """`openassist vault` resolves `~/.openassist/data/vault`; the compose stack's store is `/secrets/vault` on the `secrets` volume."""
    from core.cli.vault import _cmd_vault

    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("OPENASSIST_IN_CONTAINER", raising=False)
    monkeypatch.delenv("OPENASSIST_VAULT_DIR", raising=False)

    assert _cmd_vault(argparse.Namespace(action="status")) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[0].strip() == f"store            {vault.vault_root()}", (
        "the store path must be the first line, not buried after the custody paragraph")
    assert any("docker compose exec vault openassist vault" in line for line in lines), (
        "on a host, the command must say where the compose stack's own copy lives"
    )
    assert any("secrets" in line for line in lines[1:3]), (
        "the volume must be named, not just the command")


def test_status_in_the_credentials_container_says_nothing_about_compose(
        tmp_path, monkeypatch, capsys):
    """The compose hint is for a reader who is not looking at the real store."""
    from core.cli.vault import _cmd_vault

    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_VAULT_DIR", str(tmp_path / "secrets" / "vault"))
    monkeypatch.setenv("OPENASSIST_IN_CONTAINER", "1")

    assert _cmd_vault(argparse.Namespace(action="status")) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[0].strip() == f"store            {vault.vault_root()}"
    assert not any("docker compose exec" in line for line in lines)


# ------------------------------------------------------------ where the store resolves
# Vault, key and salt each have a variable; the explicit argument still wins.


def test_the_three_vault_paths_follow_their_own_variables(tmp_path, monkeypatch):
    """Each of the three is separately placeable, because in compose they are one volume and on a host they are three files beside a database."""
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("OPENASSIST_VAULT_DIR", str(tmp_path / "secrets" / "vault"))
    monkeypatch.setenv("OPENASSIST_VAULT_KEY_FILE", str(tmp_path / "secrets" / ".vault-key"))
    monkeypatch.setenv("OPENASSIST_VAULT_SALT_FILE", str(tmp_path / "secrets" / ".vault-salt"))

    assert vault.vault_root() == tmp_path / "secrets" / "vault"
    assert vault.key_path() == tmp_path / "secrets" / ".vault-key"
    assert vault._salt_path() == tmp_path / "secrets" / ".vault-salt"


def test_nothing_moves_for_a_host_instance_that_sets_none_of_them(tmp_path, monkeypatch):
    """The default is the only reason this change is safe to make mid-programme."""
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    for leftover in ("OPENASSIST_VAULT_DIR", "OPENASSIST_VAULT_KEY_FILE",
                     "OPENASSIST_VAULT_SALT_FILE", "OPENASSIST_POLICY_DIR"):
        monkeypatch.delenv(leftover, raising=False)

    assert vault.vault_root() == tmp_path / "vault"
    assert vault.key_path() == tmp_path / ".vault-key"
    assert vault._salt_path() == tmp_path / ".vault-salt"


def test_an_explicit_root_ignores_both_vault_variables(tmp_path, monkeypatch):
    """The foreign root, and it is the property R4 singles out."""
    foreign = tmp_path / "another-instance"
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path / "mine"))
    monkeypatch.setenv("OPENASSIST_VAULT_DIR", str(tmp_path / "mine" / "secrets"))
    monkeypatch.setenv("OPENASSIST_VAULT_KEY_FILE", str(tmp_path / "mine" / ".vault-key"))
    monkeypatch.setenv("OPENASSIST_VAULT_SALT_FILE", str(tmp_path / "mine" / ".vault-salt"))

    assert vault.key_path(foreign) == foreign / ".vault-key"
    assert vault._salt_path(foreign) == foreign / ".vault-salt"


def test_the_runtime_writable_policy_surfaces_share_one_directory(tmp_path, monkeypatch):
    """The runtime-writable policy files share one volume, and the cell mounts it read-only."""
    from core import datadir
    from core.security import rails as policy_mod
    from core.security import hoststore

    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("OPENASSIST_POLICY_DIR", str(tmp_path / "policy"))
    monkeypatch.delenv("OPENASSIST_POLICY_OVERLAY", raising=False)

    policy_vol = tmp_path / "policy"
    assert datadir.policy_dir() == policy_vol
    assert hoststore.path() == policy_vol / "provider-endpoints.json"
    assert policy_mod.overlay_path() == policy_vol / "policy-overlay.json"

    # Unset, every one of them is back on the state volume and a host is unchanged.
    monkeypatch.delenv("OPENASSIST_POLICY_DIR")
    assert hoststore.path() == tmp_path / "state" / "provider-endpoints.json"
    assert policy_mod.overlay_path() == tmp_path / "state" / "policy-overlay.json"


def test_a_foreign_root_still_reaches_the_other_instances_policy_files(tmp_path, monkeypatch):
    from core.security import hoststore

    foreign = tmp_path / "another-instance"
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path / "mine"))
    monkeypatch.setenv("OPENASSIST_POLICY_DIR", str(tmp_path / "policy"))

    assert hoststore.path(foreign) == foreign / "provider-endpoints.json"


def test_list_reads_the_foreign_vault_a_data_root_names(tmp_path, monkeypatch):
    """`list()` resolves its base the way `_entry()` does, or it answers from the wrong store."""
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path / "mine"))
    monkeypatch.delenv("OPENASSIST_VAULT_PASSPHRASE", raising=False)
    foreign = vault.LocalEncryptedStore(data_root=tmp_path / "another-instance")

    foreign.put("core", "api_token", {"token": "bearer-for-the-other-instance"})
    assert foreign.get("core", "api_token") == {"token": "bearer-for-the-other-instance"}
    assert foreign.list("core") == ("api_token",)
    # The entry is in the other instance's vault, and this process's own vault is empty, so
    # a store that ignored `data_root` for both put and list cannot pass.
    assert list((tmp_path / "another-instance" / "vault").rglob("*")), (
        "the entry was not written under the data root the store named")
    assert vault.LocalEncryptedStore().list("core") == ()
