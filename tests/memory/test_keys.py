"""Search keys written at save time (T3): only `[own]` claims get keys, a key cannot carry a new fact."""

from __future__ import annotations

import json

import pytest

from core.memory.adapters import folder, index, keyfile, store
from core.memory.app import keys
from core.memory.domain import lineage
from core.memory.factory import service as memory_service
from tests.doubles import fresh_db, scripted_asker
from tests.memory.test_curate import Scripted

DAY = "2026-09-23"
CLAIM = "Mara's sister Dana lives in Harlow"
OUTSIDE = "The marina closes at nine on Sundays"


@pytest.fixture
def mem(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_MEMORY_DIR", str(tmp_path / "memory"))
    conn = fresh_db(tmp_path / "m.db")
    yield conn
    conn.close()


@pytest.mark.parametrize(("key", "ok"), [
    ("where does Mara's sister live", True),
    ("Dana's home city", True),
    ("Mara's sibling in Harlow", True),
    ("Dana lives in Harlow at 42 Elm Street", False),       # a number and a place the claim lacks
    ("Mara's sister Dana lives with Theo", False),            # a name the claim lacks
    ("Dana works as a nurse at the hospital downtown", False),  # three new content words
    ("api_key=sk-live-0123456789abcdefghij", False),          # shaped like a secret
    ("the weather tomorrow", False),                          # shares nothing with the claim
    ("Theo's sister Dana lives where", False),                # a name the claim lacks, first in the key
    ("Avalon is where Dana lives", False),                   # a capitalised word the claim lacks, first in the key
    ("theo's sister dana lives where", False),                # a name the folder knows, in lowercase
])
def test_a_key_may_rephrase_its_claim_but_not_add_a_fact(key, ok):
    assert keys.allowed(key, CLAIM, keys.names_in(["Mara met Theo and Dana in Harlow"])) is ok


def _claims(conn) -> None:
    folder.append_claim(conn, DAY, CLAIM, "said in chat", actor="curation", trace_id="w", lineage=lineage.OWN)
    folder.append_claim(conn, DAY, OUTSIDE, "a fetched page", actor="curation", trace_id="w",
                        lineage=lineage.DERIVED)


def _model() -> Scripted:
    return Scripted({"keys": [{"claim": "C1", "keys": ["where does Mara's sister live", "Dana's home city",
                                                      "Dana lives in Harlow at 42 Elm Street"]}]})


def test_an_own_claim_gets_keys_in_its_sidecar_and_an_outside_claim_is_never_asked_about(mem):
    _claims(mem)
    model = _model()
    done = keys.write_keys(mem, trace_id="k", asker=scripted_asker(model), store=keyfile)
    listing = model.asked[0][1]["content"]
    assert CLAIM in listing and OUTSIDE not in listing
    assert (done.claims, done.keys, done.refused) == (1, 2, 1)
    note = folder.daily_path(DAY)
    sidecar = json.loads((store.root() / keyfile.path_for(note)).read_text(encoding="utf-8"))
    [(cid, kept)] = sidecar.items()
    assert kept == ["where does Mara's sister live", "Dana's home city"]
    rows = dict(mem.execute("SELECT text, own_keys FROM claims").fetchall())
    assert "home city" in rows[CLAIM] and "home city" not in rows[OUTSIDE]
    assert [h.text for h in index.search_claims(mem, "home city")] == [CLAIM]
    # Asked once: the next pass finds nothing new.
    again = keys.write_keys(mem, trace_id="k2", asker=scripted_asker(model), store=keyfile)
    assert again.why and len(model.asked) == 1


def test_a_rebuild_from_the_folder_alone_finds_the_same_claims(mem, tmp_path):
    _claims(mem)
    keys.write_keys(mem, trace_id="k", asker=scripted_asker(_model()), store=keyfile)
    before = [(h.path, h.text) for h in index.search_claims(mem, "sister home city", limit=8)]
    rebuilt = fresh_db(tmp_path / "rebuilt.db")
    index.reindex(rebuilt, force=True)
    after = [(h.path, h.text) for h in index.search_claims(rebuilt, "sister home city", limit=8)]
    assert before == after == [(folder.daily_path(DAY), CLAIM)]
    assert dict(rebuilt.execute("SELECT text, own_keys FROM claims").fetchall()) == \
        dict(mem.execute("SELECT text, own_keys FROM claims").fetchall())


def test_no_model_writes_nothing_and_the_job_step_says_so(mem):
    _claims(mem)
    said = memory_service(mem).write_keys(trace_id="k", asker=None)
    assert said["keys"] == 0 and "no local model" in said["why"]
    assert not (store.root() / keyfile.KEYS_DIR).exists()


def test_a_sidecar_write_is_on_the_write_trail_and_reverts(mem):
    _claims(mem)
    done = keys.write_keys(mem, trace_id="k", asker=scripted_asker(_model()), store=keyfile)
    assert done.audit_ids and all(done.audit_ids)
    memory_service(mem).revert_trace("k")
    index.upsert(mem, folder.daily_path(DAY))
    assert keyfile.read(folder.daily_path(DAY)) == {}
    assert index.search_claims(mem, "home city") == []


def test_a_struck_claim_carries_no_keys_and_a_paraphrase_never_outranks_the_owners_words(mem):
    folder.append_claim(mem, DAY, "The owner's home city is Harlow", "said in chat", actor="curation", trace_id="w", lineage=lineage.OWN)
    _claims(mem)
    keys.write_keys(mem, trace_id="k", asker=scripted_asker(_model()), store=keyfile)
    hits = index.search_claims(mem, "home city", limit=8)
    assert [h.text for h in hits][0] == "The owner's home city is Harlow", "the text beats a model's key"
    note = folder.daily_path(DAY)
    line = next(c for c in folder.claims(note) if c.text == CLAIM)
    folder.supersede(mem, note, line.line_no, actor="owner:api", trace_id="s", expect=CLAIM)
    assert mem.execute("SELECT own_keys FROM claims WHERE text = ? AND struck = 1", (CLAIM,)).fetchone()[0] == ""


def test_a_sealed_areas_claim_is_never_sent_for_keys(mem):
    from core.memory.app import spacescope
    folder.append_claim(mem, DAY, "The nas01 backup runs at two in the morning", "in area homelab, said in chat", actor="curation",
                        trace_id="w", lineage=lineage.OWN)
    _claims(mem)
    mem.execute("UPDATE claims SET area = 'homelab' WHERE text LIKE 'The nas01%'")
    spacescope.seal_area(mem, "homelab", True)
    model = _model()
    keys.write_keys(mem, trace_id="k", asker=scripted_asker(model), store=keyfile)
    assert "nas01" not in model.asked[0][1]["content"]


def test_a_sidecar_is_pruned_to_live_claims_and_goes_with_its_note(mem):
    _claims(mem)
    keys.write_keys(mem, trace_id="k", asker=scripted_asker(_model()), store=keyfile)
    note = folder.daily_path(DAY)
    assert keyfile.notes() == [note]
    expected = __import__("core.memory.adapters.safe_write", fromlist=["x"]).read_for_write(note)[0]
    folder.delete(mem, note, expected_sha256=expected, actor="owner:api", trace_id="d")
    assert keys.prune(mem, keyfile, trace_id="p") == 1
    assert keyfile.notes() == [] and not (store.root() / keyfile.path_for(note)).exists()
