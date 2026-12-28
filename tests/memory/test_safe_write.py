"""The write primitive (AGENTS.md invariant 7): the only way the product touches a note."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
from dataclasses import dataclass
from pathlib import Path

import pytest

from core.memory.adapters import revert as revert_mod
from core.memory.adapters import safe_write as sw
from core.memory.adapters import store, write_audit
from core.memory.adapters.store import OutsideFolder

HOSTILE_FRONTMATTER = (
    "---\n"
    'Source: "the owner\'s inbox"\n'
    "title: 'A note with hostile frontmatter'\n"
    "# provenance below; do not reorder\n"
    "\n"
    "tags:\n"
    "  - alpha\n"
    "  - beta gamma\n"
    "aliases: [old-name, older-name]\n"
    "extra:\n"
    "  nested: value\n"
    "  deeper:\n"
    "    still: here\n"
    "summary: >\n"
    "  a folded scalar\n"
    "  over two lines\n"
    "status: draft\n"
    "created: 2019-03-04\n"
    "ns: work\n"
    "---\n"
)
HOSTILE_NOTE = HOSTILE_FRONTMATTER + "\n# A note with hostile frontmatter\n\nThe original body.\n"


def frontmatter_block(path: Path) -> bytes:
    """The raw block bytes, fences included — byte-level on purpose: a parser is exactly
    the thing that would hide a change in quoting, ordering or whitespace."""
    raw = path.read_bytes()
    assert raw.startswith(b"---\n"), f"{path} has no frontmatter to compare"
    end = raw.index(b"\n---\n", 4)
    return raw[: end + len(b"\n---\n")]


def strays(directory: Path) -> list[str]:
    """Anything beside the notes: a `tmp*` survivor is a temp file the atomic write failed
    to clean up."""
    return sorted(p.name for p in directory.iterdir()
                  if not p.name.endswith(".md") and not p.name.endswith(".lock"))


@dataclass(frozen=True)
class Vault:
    root: Path
    brains: Path
    audit: Path

    def path(self, ns: str, relative: str) -> Path:
        return self.brains / ns / relative

    def note(self, ns: str, relative: str, text: str | bytes = HOSTILE_NOTE) -> Path:
        path = self.path(ns, relative)
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(text, bytes):
            path.write_bytes(text)
        else:
            path.write_text(text, encoding="utf-8")
        return path

    def records(self, trace_id: str) -> list[dict]:
        """Every audit record for one trace, read from the files — the refusal tests have
        no receipt to read, since the primitive raised before producing one."""
        out: list[dict] = []
        for path in sorted(self.audit.rglob("memwrite-*.jsonl")):
            for line in path.read_text(encoding="utf-8").splitlines():
                if line.strip() and json.loads(line).get("trace_id") == trace_id:
                    out.append(json.loads(line))
        return out

    def phases(self, trace_id: str) -> list[str]:
        return [r.get("phase") for r in self.records(trace_id)]


@pytest.fixture
def vault(tmp_path, monkeypatch) -> Vault:
    root = tmp_path / "vault"
    brains, audit = root / "memory", root / "audit"
    (brains / "work").mkdir(parents=True)
    audit.mkdir(parents=True)
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(root))
    monkeypatch.setenv("OPENASSIST_MEMORY_DIR", str(brains))
    monkeypatch.setenv("OPENASSIST_AUDIT_DIR", str(audit))
    resolved = store.root().resolve()
    assert resolved == brains.resolve(), f"tests must run against the scratch vault, got {resolved}"
    return Vault(root=root, brains=brains, audit=audit)


def test_a_stale_sha_refuses_and_leaves_the_file_and_the_audit_untouched(vault):
    """Read, someone else edits, we write with the sha we read: a failure here silently clobbers a concurrent edit."""
    path = vault.note("work", "a.md")
    expected, _, _ = sw.read_for_write("work/a.md")
    path.write_text(HOSTILE_NOTE + "\nAn edit made by someone who is not us.\n", encoding="utf-8")
    before = path.read_bytes()

    with pytest.raises(sw.Diverged) as caught:
        sw.safe_write("work/a.md", expected_sha256=expected, body="ours", trace_id="t-stale")

    assert "a.md" in str(caught.value) and expected[:6] in str(caught.value)
    assert path.read_bytes() == before, "a refusal that already wrote is not a refusal"
    assert "commit" not in vault.phases("t-stale")
    assert strays(path.parent) == []


def test_new_file_on_an_existing_note_diverges(vault):
    """A retried create must never overwrite what the first attempt already wrote."""
    path = vault.note("work", "a.md")
    before = path.read_bytes()
    with pytest.raises(sw.Diverged):
        sw.safe_write("work/a.md", expected_sha256=sw.NEW_FILE, body="clobber",
                      trace_id="t-create-over")
    assert path.read_bytes() == before
    assert "commit" not in vault.phases("t-create-over")


def test_a_deleted_note_diverges_rather_than_being_resurrected(vault):
    path = vault.note("work", "a.md")
    expected, _, _ = sw.read_for_write("work/a.md")
    path.unlink()
    with pytest.raises(sw.Diverged):
        sw.safe_write("work/a.md", expected_sha256=expected, body="back", trace_id="t-deleted")
    assert not path.exists()
    assert "commit" not in vault.phases("t-deleted")


def test_the_receipt_carries_the_sha_the_next_write_needs(vault):
    """Two edits in a row is the ordinary case; a stale receipt cannot write twice."""
    vault.note("work", "a.md")
    first_sha, _, _ = sw.read_for_write("work/a.md")
    first = sw.safe_write("work/a.md", expected_sha256=first_sha, body="First.\n", trace_id="t1")
    second = sw.safe_write("work/a.md", expected_sha256=first.sha256_after, body="Second.\n",
                           trace_id="t2")
    assert second.sha256_before == first.sha256_after
    assert second.sha256_after == store.read("work/a.md").sha256
    with pytest.raises(sw.Diverged):
        sw.safe_write("work/a.md", expected_sha256=first_sha, body="Third.\n", trace_id="t3")


def test_a_relative_path_escaping_the_folder_raises_and_writes_nothing(vault):
    victim = vault.root / "outside.md"
    victim.write_text("---\ntitle: private\n---\n\nPrivate note.\n")
    before = victim.read_bytes()
    with pytest.raises(OutsideFolder):
        sw.safe_write("work/../../outside.md", expected_sha256=sw.NEW_FILE,
                      body="from outside the folder", trace_id="t-escape")
    assert victim.read_bytes() == before
    assert vault.records("t-escape") == []


def test_the_folder_itself_is_not_a_note(vault):
    for relative in ("", ".", "work/.."):
        with pytest.raises((OutsideFolder, sw.SafeWriteError)):
            sw.safe_write(relative, expected_sha256=sw.NEW_FILE, body="", trace_id="t-root")


def test_every_key_the_caller_did_not_name_survives_byte_for_byte(vault):
    """On a body-only write and on one naming a key; order included, the new key before the fence."""
    path = vault.note("work", "hostile.md")
    before_block = frontmatter_block(path)
    expected, block, _ = sw.read_for_write("work/hostile.md")
    assert block.encode("utf-8") == before_block, "read_for_write hands back the raw block"

    receipt = sw.safe_write("work/hostile.md", expected_sha256=expected,
                            body="A completely different body.\n", trace_id="t-body")
    assert frontmatter_block(path) == before_block
    assert receipt.created_note is False and receipt.index_dirty is True

    sw.safe_write("work/hostile.md", expected_sha256=receipt.sha256_after, body="Again.\n",
                  meta={"status": "published", "reviewed": "yes"}, trace_id="t-meta")
    after = frontmatter_block(path).decode("utf-8")
    kept = HOSTILE_FRONTMATTER.replace("status: draft\n", "status: published\n")
    kept = kept.replace("ns: work\n---\n", "ns: work\nreviewed: yes\n---\n")
    assert after == kept
    assert store.read("work/hostile.md").tags == ("alpha", "beta gamma")


@pytest.mark.parametrize("key", ["created", "Created", "created\xa0"])
def test_created_is_refused_by_name_on_a_rewrite(vault, key):
    """Compared the way readers compare, stripped and case-folded: `created\\xa0` renders as
    `created : …` and would show the provenance key with a forged value."""
    path = vault.note("work", "hostile.md")
    before = path.read_bytes()
    expected, _, _ = sw.read_for_write("work/hostile.md")
    with pytest.raises(sw.ImmutableKey):
        sw.safe_write("work/hostile.md", expected_sha256=expected, body="New.\n",
                      meta={key: "1999-01-01"}, trace_id="t-imm")
    assert path.read_bytes() == before
    assert "commit" not in vault.phases("t-imm")


def test_created_may_be_authored_on_a_new_note_and_never_restamped(vault):
    """Authoring a date on a note that does not exist destroys nothing; restamping one that does is the defect."""
    receipt = sw.safe_write("work/new.md", expected_sha256=sw.NEW_FILE, body="A new note.\n",
                            meta={"title": "Fresh", "created": "2026-08-12"}, trace_id="t-new")
    assert b"created: 2026-08-12\n" in frontmatter_block(vault.path("work", "new.md"))
    with pytest.raises(sw.ImmutableKey):
        sw.safe_write("work/new.md", expected_sha256=receipt.sha256_after, body="Edited.\n",
                      meta={"created": "1999-01-01"}, trace_id="t-new-2")


@pytest.mark.parametrize("shape", [
    pytest.param({"meta": {"tags": "career\x0bcreated: 1999-01-01\x0bns: health"}},
                 id="a-value-carrying-a-line-break-readers-honour"),
    pytest.param({"meta": {"tags": ["one\ncreated: 2026-01-01"]}}, id="a-sequence-item-with-a-newline"),
    pytest.param({"block": "---\ntitle: forged\ncreated: 1999-01-01\nns: work\n---\n"},
                 id="a-verbatim-block-that-restamps-created"),
])
def test_created_is_refused_by_effect(vault, shape):
    """An input validator only refuses what it recognises: whatever route the bytes took."""
    path = vault.note("work", "inject.md")
    before = path.read_bytes()
    expected, _, _ = sw.read_for_write("work/inject.md")
    with pytest.raises(sw.SafeWriteError):
        sw.safe_write("work/inject.md", expected_sha256=expected, body="b\n",
                      trace_id="t-effect", **shape)
    assert path.read_bytes() == before
    assert "commit" not in vault.phases("t-effect")


def test_a_body_that_opens_with_its_own_block_cannot_forge_frontmatter(vault):
    """A body opening with `---` on a note with no block would BECOME the block."""
    vault.note("work", "plain.md", "just a body, no frontmatter\n")
    expected, block, _ = sw.read_for_write("work/plain.md")
    assert block == ""
    with pytest.raises(sw.SafeWriteError):
        sw.safe_write("work/plain.md", expected_sha256=expected,
                      body="---\ntitle: forged\n---\n\nmilk\n", trace_id="t-forge")
    assert vault.path("work", "plain.md").read_text() == "just a body, no frontmatter\n"


def test_a_list_value_writes_a_block_sequence_in_the_files_own_indent(vault):
    """A block sequence, in the file's own indent (column zero here), not restyled."""
    path = vault.note("work", "a.md", "---\ntitle: t\ntags:\n- one\n---\nbody\n")
    expected, _, body = sw.read_for_write("work/a.md")
    sw.safe_write("work/a.md", expected_sha256=expected, body=body,
                  meta={"tags": ["one", "two"]}, trace_id="t", actor="test")
    assert path.read_text() == "---\ntitle: t\ntags:\n- one\n- two\n---\nbody\n"


def test_frontmatter_is_still_accepted_as_the_older_name_of_meta(vault):
    path = vault.note("work", "a.md", "---\ntitle: t\n---\nbody\n")
    expected, _, body = sw.read_for_write("work/a.md")
    sw.safe_write("work/a.md", expected_sha256=expected, body=body,
                  frontmatter={"title": "renamed"}, trace_id="t")
    assert path.read_text() == "---\ntitle: renamed\n---\nbody\n"
    with pytest.raises(sw.SafeWriteError):
        sw.safe_write("work/a.md", expected_sha256=store.read("work/a.md").sha256,
                      body=body, meta={"title": "x"}, frontmatter={"title": "y"}, trace_id="t")


def test_the_crash_window_is_visible_and_leaves_the_note_whole(vault, monkeypatch):
    """A crash between the temp write and the rename leaves the original intact and no temp file."""
    path = vault.note("work", "hostile.md")
    before = path.read_bytes()
    expected, _, _ = sw.read_for_write("work/hostile.md")

    def boom(*args, **kwargs):
        raise RuntimeError("simulated crash between the temp write and the rename")

    monkeypatch.setattr(os, "replace", boom)
    with pytest.raises(RuntimeError):
        sw.safe_write("work/hostile.md", expected_sha256=expected, body="never lands\n",
                      trace_id="t-crash")

    assert path.read_bytes() == before
    assert strays(path.parent) == [], "the temp file must be unlinked in a finally"
    assert vault.phases("t-crash") == ["intent"]
    assert vault.records("t-crash")[0]["sha256_before"] == expected


def test_the_retained_diff_reconstructs_the_original_byte_for_byte(vault):
    """The diff is of the WHOLE file, so the block comes back with the body."""
    path = vault.note("work", "hostile.md")
    original = path.read_text(encoding="utf-8")
    expected, _, _ = sw.read_for_write("work/hostile.md")

    receipt = sw.safe_write(
        "work/hostile.md", expected_sha256=expected,
        body="A rewritten body.\n\nWith a second paragraph.\n",
        meta={"status": "published"}, trace_id="t-diff", approval_id="ap-42")

    diff = Path(receipt.diff_path).read_bytes().decode("utf-8")
    after = path.read_text(encoding="utf-8")
    assert after != original
    assert revert_mod.reverse_apply(diff, after) == original

    records = sw.audit_records(receipt.audit_id)
    assert [r["phase"] for r in records] == ["intent", "commit"]
    commit = records[-1]
    assert commit["trace_id"] == "t-diff" and commit["approval_id"] == "ap-42"
    assert commit["sha256_before"] == expected and commit["sha256_after"] == receipt.sha256_after
    assert commit["diff_sha256"] == hashlib.sha256(diff.encode("utf-8")).hexdigest()
    assert commit["frontmatter_keys_changed"] == ["status"]
    # Named so `core.security.audit.ingest` (which globs `gateway-*.jsonl`) never mistakes
    # a note write for a tool decision.
    assert Path(receipt.audit_path).name.startswith("memwrite-")


def test_block_writes_exact_bytes_and_revert_puts_them_back(vault):
    """`block=` is what `revert` passes: the restored file is bytes, not a projection onto named keys."""
    path = vault.note("work", "hostile.md")
    original = path.read_bytes()
    expected, block, body = sw.read_for_write("work/hostile.md")

    new_block = block.replace("status: draft\n", "").replace("summary: >\n  a folded scalar\n"
                                                              "  over two lines\n", "")
    receipt = sw.safe_write("work/hostile.md", expected_sha256=expected, body=body,
                            block=new_block, trace_id="t-block")
    assert path.read_bytes() == (new_block + body).encode("utf-8")
    assert sorted(receipt_keys(receipt)) == ["status", "summary"]

    revert_mod.revert(None, receipt.audit_id, trace_id="undo")
    assert path.read_bytes() == original, "byte-for-byte, or it is not an undo"


def receipt_keys(receipt: sw.WriteReceipt) -> list[str]:
    return sw.audit_records(receipt.audit_id)[-1]["frontmatter_keys_changed"]


def test_new_file_creates_the_note_and_invents_no_frontmatter(vault):
    receipt = sw.safe_write("work/fresh.md", expected_sha256=sw.NEW_FILE,
                            body="# Fresh\n\nA brand new note.\n", trace_id="t-new")
    raw = vault.path("work", "fresh.md").read_text(encoding="utf-8")
    assert raw == "# Fresh\n\nA brand new note.\n"
    assert receipt.created_note is True and receipt.sha256_before == sw.NEW_FILE
    assert receipt.sha256_after == store.read("work/fresh.md").sha256
    assert "commit" in vault.phases("t-new")


def test_new_file_with_meta_creates_the_block(vault):
    sw.safe_write("work/fresh.md", expected_sha256=sw.NEW_FILE, body="Body.\n",
                  meta={"title": "Fresh", "tags": "[alpha]"}, trace_id="t-new-fm")
    assert vault.path("work", "fresh.md").read_text() == "---\ntitle: Fresh\ntags: [alpha]\n---\nBody.\n"


def test_a_note_that_is_not_valid_utf8_is_refused_not_rewritten(vault):
    """`store.read` decodes with errors="replace", so its sha is lossy."""
    path = vault.note("work", "broken.md", b"---\ntitle: broken\n---\n\nbody \xff\xfe more\n")
    before = path.read_bytes()
    with pytest.raises(sw.NotUTF8):
        sw.safe_write("work/broken.md", expected_sha256=store.read("work/broken.md").sha256,
                      body="repaired\n", trace_id="t-utf8")
    assert path.read_bytes() == before
    assert "commit" not in vault.phases("t-utf8") and strays(path.parent) == []


def test_a_body_that_cannot_be_encoded_raises_the_documented_exception(vault):
    """A lone surrogate is routine in model output; refused before the directory tree and lock exist."""
    with pytest.raises(sw.SafeWriteError):
        sw.safe_write("work/surrogate.md", expected_sha256=sw.NEW_FILE, body="\ud800",
                      trace_id="t-surrogate")
    assert not vault.path("work", "surrogate.md").exists()


def test_a_refusal_leaves_no_lock_file_inside_the_vault(vault):
    """The lock is created before verification and never unlinked."""
    vault.note("work", "real.md")
    for name in ("real.md", "ghost.md"):
        with pytest.raises(sw.Diverged):
            sw.safe_write(f"work/{name}", expected_sha256="0" * 64, body="x\n", trace_id="t-lock")
    assert [p.name for p in (vault.brains / "work").iterdir() if p.suffix == ".lock"] == []
    assert not vault.path("work", "ghost.md").exists()
    assert (vault.audit / "locks").is_dir(), "the lock lives in the audit dir, not the vault"


# `folder.delete` is a thin call into `safe_delete`; everything below holds it to the same bar
# as `safe_write`: the same lock, compare-and-swap, fsynced intent/commit pair, no stray files.


def test_safe_delete_refuses_new_file_a_stale_sha_and_a_missing_note(vault):
    path = vault.note("work", "a.md")
    real_sha, _, _ = sw.read_for_write("work/a.md")

    # NEW_FILE means "nothing here yet" — never a fact a delete can act on.
    with pytest.raises(sw.SafeWriteError):
        sw.safe_delete("work/a.md", expected_sha256=sw.NEW_FILE, trace_id="t-delete-new")
    assert path.exists()

    with pytest.raises(sw.Diverged) as caught:
        sw.safe_delete("work/a.md", expected_sha256="0" * 64, trace_id="t-delete-stale")
    assert caught.value.expected == "0" * 64 and caught.value.found == real_sha
    assert path.exists(), "a refusal that already deleted is not a refusal"
    assert "commit" not in vault.phases("t-delete-stale")

    with pytest.raises(sw.Diverged) as caught:
        sw.safe_delete("work/ghost.md", expected_sha256=real_sha, trace_id="t-delete-ghost")
    assert caught.value.found is None, "nothing on disk to compare against is its own fact"


def test_safe_delete_takes_the_lock_fsyncs_and_leaves_no_stray(vault, monkeypatch):
    # The suite's autouse fixture makes fsync a no-op; this wall re-installs a spy, so it still
    # fails when production stops fsyncing the records, the diff or the directory.
    path = vault.note("work", "gone.md")
    synced: list[tuple[str, bool]] = []
    for module in (write_audit, sw):
        monkeypatch.setattr(module, "_fsync", lambda fd: synced.append(("file", path.exists())))
        monkeypatch.setattr(module, "_fsync_dir",
                            lambda d: synced.append(("dir", path.exists())))
    real_sha, _, _ = sw.read_for_write("work/gone.md")
    receipt = sw.safe_delete("work/gone.md", expected_sha256=real_sha, trace_id="t-delete-ok")
    assert not path.exists()
    assert receipt.sha256_before == real_sha
    assert receipt.sha256_after == sw.GONE, "GONE (nothing here NOW), never NEW_FILE"
    assert vault.phases("t-delete-ok") == ["intent", "commit"]
    assert [kind for kind, _ in synced].count("file") >= 3, "the diff, intent and commit are fsynced"
    assert ("dir", True) in synced and ("dir", False) in synced, "the diff's directory is fsynced"
    assert strays(path.parent) == []
    record = vault.records("t-delete-ok")[-1]
    assert record["op"] == "delete" and record["abs_path"] == str(path)
    # THE LOCK WAS RELEASED, not held past the call: a second delete right after resolves
    # immediately (`Diverged`, `found is None`) instead of hanging on `_LOCK_TIMEOUT_S`.
    with pytest.raises(sw.Diverged) as caught:
        sw.safe_delete("work/gone.md", expected_sha256=real_sha, trace_id="t-delete-again")
    assert caught.value.found is None


def test_a_folder_swapped_for_a_link_after_the_last_check_deletes_nothing_outside_the_notes(vault, monkeypatch, tmp_path):
    """The agent writes the notes folder."""
    path = vault.note("work", "sub/a.md")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "a.md").write_bytes(path.read_bytes())          # the same bytes: the re-hash reads it through the link and agrees
    real_sha, _, _ = sw.read_for_write("work/sub/a.md")
    intent_written = []
    appended, reread = sw._append_record, sw._read_bytes

    def mark_intent(file, record):
        appended(file, record)
        intent_written.append(record["phase"] == "intent")

    def swap_after_the_rehash(target):
        got = reread(target)
        if any(intent_written) and path.parent.is_dir() and not path.parent.is_symlink():
            shutil.rmtree(path.parent)
            path.parent.symlink_to(outside, target_is_directory=True)
        return got

    monkeypatch.setattr(sw, "_append_record", mark_intent)
    monkeypatch.setattr(sw, "_read_bytes", swap_after_the_rehash)
    with pytest.raises(OSError):
        sw.safe_delete("work/sub/a.md", expected_sha256=real_sha, trace_id="t-delete-swapped")
    assert path.parent.is_symlink(), "the control: the swap happened"
    assert (outside / "a.md").exists(), "the console followed the link and deleted a note outside the folder"
    assert "commit" not in vault.phases("t-delete-swapped")


def test_safe_delete_retains_a_diff_revert_reconstructs_from(vault):
    path = vault.note("work", "hostile.md")
    original = path.read_text(encoding="utf-8")
    expected, _, _ = sw.read_for_write("work/hostile.md")
    receipt = sw.safe_delete("work/hostile.md", expected_sha256=expected,
                             trace_id="t-delete-diff")
    diff = Path(receipt.diff_path).read_bytes().decode("utf-8")
    assert revert_mod.reverse_apply(diff, "") == original


def test_revert_re_creates_a_deleted_note_byte_for_byte(vault):
    path = vault.note("work", "hostile.md")
    original = path.read_bytes()
    expected, _, _ = sw.read_for_write("work/hostile.md")
    receipt = sw.safe_delete("work/hostile.md", expected_sha256=expected, trace_id="t-del-undo")
    assert not path.exists()

    reverted = revert_mod.revert(None, receipt.audit_id, trace_id="undo-delete")
    assert reverted.path == "work/hostile.md"
    assert path.read_bytes() == original, "byte-for-byte, or it is not an undo"


def test_a_host_instance_puts_all_three_in_the_same_directory(tmp_path, monkeypatch):
    """Three resolvers (the gateway's ledger, the note trail, `vault.jsonl`) answer the same directory on a host."""
    from core.security import audit as audit_mod

    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    for leftover in ("OPENASSIST_AUDIT_DIR", "OPENASSIST_MEMWRITE_DIR",
                     "OPENASSIST_VAULT_AUDIT_DIR"):
        monkeypatch.delenv(leftover, raising=False)

    assert audit_mod.audit_dir() == tmp_path / "audit"
    assert audit_mod.memwrite_dir() == audit_mod.audit_dir()
    assert audit_mod.vault_audit_dir() == audit_mod.audit_dir()


def test_the_write_trail_leaves_the_gateways_ledger_when_it_is_asked_to(tmp_path, monkeypatch):
    """The trail takes all FIVE call sites with it, `audit_records`."""
    from core.memory.adapters import safe_write as safe_write_mod
    from core.memory.adapters import write_audit as write_audit_mod
    from core.security import audit as audit_mod

    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("OPENASSIST_AUDIT_DIR", str(tmp_path / "audit"))
    monkeypatch.setenv("OPENASSIST_MEMWRITE_DIR", str(tmp_path / "memwrite"))

    assert audit_mod.audit_dir() == tmp_path / "audit"
    assert audit_mod.memwrite_dir() == tmp_path / "memwrite"

    assert safe_write_mod._lock_path_for(tmp_path / "a-note.md").parent == \
        tmp_path / "memwrite" / "locks"
    assert write_audit_mod._retain_diff("a-write", "x").parent == tmp_path / "memwrite" / "memwrite"

    # And the reader: `audit_records` scans `memwrite-*.jsonl`; if it still looked in the
    # ledger it would find none and every write would report no durable record.
    (tmp_path / "memwrite").mkdir(parents=True, exist_ok=True)
    (tmp_path / "memwrite" / "memwrite-20260920.jsonl").write_text(
        '{"audit_id": "abc", "kind": "intent"}\n', encoding="utf-8")
    assert [r["kind"] for r in safe_write_mod.audit_records("abc")] == ["intent"]


def test_the_vault_trail_follows_the_credentials_process(tmp_path, monkeypatch):
    """`vault.jsonl` is neither the guard's ledger nor a note's trail."""
    from core.security import audit as audit_mod
    from core.security import vault as vault_mod

    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("OPENASSIST_AUDIT_DIR", str(tmp_path / "audit"))
    monkeypatch.setenv("OPENASSIST_VAULT_AUDIT_DIR", str(tmp_path / "secrets"))

    assert vault_mod.audit_path() == tmp_path / "secrets" / "vault.jsonl"
    assert audit_mod.audit_dir() == tmp_path / "audit"


def _table_memory_file_mode() -> int:
    table = Path(__file__).resolve().parents[2] / "deploy" / "uids.table"
    for raw in table.read_text(encoding="utf-8").splitlines():
        words = raw.split("#")[0].split()
        if words[:2] == ["volume", "memory"]:
            return int(words[4], 8)
    raise AssertionError("deploy/uids.table has no memory volume row")


def _written_mode(vault: Vault, name: str) -> int:
    sw.safe_write(f"work/{name}", expected_sha256=sw.NEW_FILE, body="A note.\n", trace_id=f"t-{name}")
    return vault.path("work", name).stat().st_mode & 0o7777


def test_a_note_written_in_a_container_has_the_tables_memory_mode(vault, monkeypatch):
    """The console writes the notes and the room reads them, so a note takes the table's `memory` mode (the group reads it), not 0644."""
    from core import runtime
    monkeypatch.setattr(runtime, "in_container", lambda: True)
    old = os.umask(0o007)
    try:
        created = _written_mode(vault, "in-container.md")
        # A rewrite replaces the file through a new temp: the mode must survive that too.
        expected, _, _ = sw.read_for_write("work/in-container.md")
        sw.safe_write("work/in-container.md", expected_sha256=expected, body="Again.\n",
                      trace_id="t-rewrite")
        rewritten = vault.path("work", "in-container.md").stat().st_mode & 0o7777
    finally:
        os.umask(old)
    assert created == rewritten == _table_memory_file_mode() == 0o640


def test_negative_control_a_host_note_keeps_the_owners_own_mode(vault, monkeypatch):
    from core import runtime
    monkeypatch.setattr(runtime, "in_container", lambda: False)
    assert _written_mode(vault, "on-host.md") == 0o644 != _table_memory_file_mode()
