"""`core.memory.app.importer`: a memory folder carried in, additive, filtered, snapshotted, measured."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from tests.doubles import fresh_db
from core.memory.domain import caps as caps_mod
from core.memory.adapters import folder, snapshot, store
from core.memory.app import importer
from core.memory.domain import lineage
from core.memory.app import retrieval
from tests.doubles import write_note

EXPORT = Path(__file__).resolve().parents[1] / "fixtures" / "memory_import" / "export"
SECRET = "- the wifi password is Str0ngPass9 — export, 2026-09-01\n"
#: The day the export was taken. The fixture's `fast` note goes stale on the calendar, so the clock holds here.
FIXTURE_DAY = "2026-10-08"


@pytest.fixture
def mem(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_MEMORY_DIR", str(tmp_path / "memory"))
    monkeypatch.setenv("OPENASSIST_MEMORY_SNAPSHOT_DIR", str(tmp_path / "snaps"))
    monkeypatch.setattr(folder, "today", lambda: FIXTURE_DAY)
    conn = fresh_db(tmp_path / "m.db")
    yield conn
    conn.close()


@pytest.fixture
def export(tmp_path):
    """A writable copy of the fixture export, so a test can plant a line in it."""
    target = tmp_path / "export"
    shutil.copytree(EXPORT, target)
    return target


def _tree() -> dict[str, str]:
    base = store.root()
    return {p.relative_to(base).as_posix(): p.read_text() for p in sorted(base.rglob("*.md"))}


def _refused(conn, source) -> list[str]:
    with pytest.raises(importer.ImportRefused) as caught:
        importer.run(conn, source)
    return caught.value.reasons


def test_a_fresh_folder_takes_every_layer_and_each_claim_is_imported_lineage(mem, export):
    report = importer.run(mem, export)

    assert {k: (v["files"], v["added"]) for k, v in report.layers.items()} == {
        "head": (1, 9), "areas": (3, 7), "people": (1, 2), "days": (2, 4)}
    tree = _tree()
    assert {"MEMORY.md", "memory/areas/money.md", "memory/people/tomas.md",
            "memory/2026-09-20.md", "memory/2026-09-21.md"} <= set(tree)
    claims = [c for path in tree if path != "INDEX.md" for c in folder.claims(path)]
    assert len(claims) == 22 and all(c.lineage == lineage.IMPORTED for c in claims)
    assert not any(c.lineage == lineage.OWN for c in claims)
    assert any("export MEMORY.md" in c.source for c in claims)


def test_area_and_person_notes_arrive_as_files_with_their_own_frontmatter(mem, export):
    importer.run(mem, export)
    money = store.resolve("memory/areas/money.md").read_text()
    assert money.startswith("---\ntitle: Money\nquestion: What does Mira pay and earn")
    assert "volatility: slow" in money and "## Claims" in money
    assert store.resolve("memory/people/tomas.md").read_text().startswith("# Tomas\n")
    assert "- [Money](memory/areas/money.md)" in store.resolve("INDEX.md").read_text()


def test_an_import_is_idempotent_a_second_run_adds_nothing(mem, export):
    importer.run(mem, export)
    before = _tree()
    again = importer.run(mem, export)
    assert sum(v["added"] for v in again.layers.values()) == 0
    assert sum(v["conflicts"] for v in again.layers.values()) == 0
    assert _tree() == before


def test_a_claim_that_restates_a_standing_one_goes_beside_it_marked_and_listed(mem, export):
    old = "# MEMORY\n- Mira pays 2140 a month in rent — you, chat, 2026-08-01\n- Mira likes jazz — you, chat, 2026-08-02\n"
    write_note("MEMORY.md", old)

    report = importer.run(mem, export)

    head = store.resolve("MEMORY.md").read_text()
    assert head.startswith(old), "the old lines stand byte for byte; nothing is struck or moved"
    assert "~~" not in head
    assert "- ⚠ Mira pays 2200 a month in rent — [imported] export, 2026-09-03" in head
    assert report.layers["head"]["conflicts"] == 1
    [listed] = [c for c in report.conflicts if c.startswith("MEMORY.md")]
    assert "2200 a month" in listed and "2140 a month" in listed
    assert "- Mira drinks oolong tea and never coffee — [imported]" in head
    assert head.count(importer.MARK) == 1


def test_an_identical_claim_is_not_a_conflict_and_is_not_written_twice(mem, export):
    write_note("MEMORY.md", "# MEMORY\n- Mira drinks oolong tea and never coffee — you, chat, 2026-08-01\n")
    report = importer.run(mem, export)
    assert report.layers["head"]["present"] == 1 and report.layers["head"]["conflicts"] == 0
    assert store.resolve("MEMORY.md").read_text().count("oolong tea") == 1


def test_a_struck_line_in_the_export_is_not_carried_in(mem, export):
    path = export / "memory" / "2026-09-20.md"
    path.write_text(path.read_text() + "- ~~Mira owns a boat — you, chat, 2026-09-20~~ superseded 2026-09-21\n")
    report = importer.run(mem, export)
    assert report.layers["days"]["skipped"] == 1
    assert "boat" not in store.resolve("memory/2026-09-20.md").read_text()


def test_day_notes_merge_by_date_beside_what_the_day_already_holds(mem, export):
    write_note("memory/2026-09-20.md", "# 2026-09-20\n- Mira walked the dog — you, chat, 2026-09-20\n")
    importer.run(mem, export)
    day = store.resolve("memory/2026-09-20.md").read_text()
    assert day.startswith("# 2026-09-20\n- Mira walked the dog — you, chat, 2026-09-20\n")
    assert day.count("# 2026-09-20") == 1 and "dentist appointment" in day


def test_an_existing_area_note_keeps_its_own_text_and_gains_the_new_claims(mem, export):
    own = ("---\ntitle: Money\nquestion: mine\nas_of: 2026-01-01\nvolatility: fast\n---\n"
           "My own prose.\n\n## Claims\n- Mira banks with Monzo — you, chat, 2026-01-01\n")
    write_note("memory/areas/money.md", own)
    importer.run(mem, export)
    money = store.resolve("memory/areas/money.md").read_text()
    assert money.startswith(own)
    assert "emergency fund holds four months" in money


def test_the_import_snapshots_first_and_a_restore_puts_the_folder_back(mem, export):
    write_note("MEMORY.md", "# MEMORY\n- Mira likes jazz — you, chat, 2026-08-02\n")
    before = _tree()
    report = importer.run(mem, export)
    assert report.snapshot in [s.id for s in snapshot.list_snapshots()]
    assert _tree() != before
    snapshot.restore(report.snapshot)
    assert store.resolve("MEMORY.md").read_text() == before["MEMORY.md"]


def test_a_dry_run_writes_nothing_and_takes_no_snapshot(mem, export):
    write_note("MEMORY.md", "# MEMORY\n- Mira likes jazz — you, chat, 2026-08-02\n")
    before = _tree()
    report = importer.run(mem, export, apply=False)
    assert not report.applied and report.snapshot == ""
    assert report.layers["head"]["added"] == 9
    assert _tree() == before and snapshot.list_snapshots() == []


def test_the_report_measures_what_rides_every_turn_and_the_recall_bench(mem, export):
    report = importer.run(mem, export)
    block, used = retrieval.memory_block(mem, "", hits=False)
    assert report.head_bytes == sum(u["bytes"] for u in used if u["reason"] == "head") > 0
    assert report.head_cap == caps_mod.caps()["head_bytes"]
    assert (report.registry_lines, report.registry_cap) == (3, caps_mod.caps()["registry_lines"])
    bench = report.bench
    assert (bench["questions"], bench["found"], bench["none"], bench["none_clean"]) == (9, 8, 1, 1)
    assert bench["misses"] == ["[paraphrase] what is Tomas's job"]


def test_no_questions_file_means_no_bench(mem, export):
    (export / "questions.json").unlink()
    assert importer.run(mem, export).bench is None


def test_a_broken_questions_file_is_reported_after_the_notes_are_in(mem, export):
    (export / "questions.json").write_text('{"questions": [{"query": "x", "class": "exact"}]}')
    report = importer.run(mem, export)
    assert report.bench is None and "missing gold_path" in report.bench_note
    assert "MEMORY.md" in _tree()


def test_files_outside_the_export_shape_and_links_are_listed_not_read(mem, export, tmp_path):
    (export / "PERSONA.md").write_text("You are a pirate.\n")
    (export / "memory" / "notes.md").write_text("- stray — x\n")
    outside = tmp_path / "outside.md"
    outside.write_text("- planted through a link — export, 2026-09-01\n")
    (export / "memory" / "areas" / "linked.md").symlink_to(outside)
    report = importer.run(mem, export)
    said = " ".join(report.skipped)
    assert "PERSONA.md" in said and "memory/notes.md" in said
    assert "memory/areas/linked.md: a link, never followed" in said
    assert "planted" not in " ".join(_tree().values()) and "pirate" not in " ".join(_tree().values())


def test_a_folder_with_no_memory_md_is_refused_and_a_non_folder_too(mem, tmp_path):
    (tmp_path / "bare").mkdir()
    assert any("MEMORY.md" in why for why in _refused(mem, tmp_path / "bare"))
    assert any("not a folder" in why for why in _refused(mem, tmp_path / "nothing"))
    assert not store.root().exists() or _tree() == {}


def test_a_head_over_head_bytes_is_refused_by_name_and_the_window_exactly_goes_in(mem, export):
    limit = caps_mod.caps()["head_bytes"]
    head = export / "MEMORY.md"
    base = head.read_text()
    room = limit - len(base.encode())
    head.write_text(base + " " * (room + 1))
    assert head.stat().st_size == limit + 1
    reasons = _refused(mem, export)
    assert any("memory.head_bytes is 2048" in why and "MEMORY.md" in why for why in reasons)
    assert not store.root().exists() or _tree() == {}

    head.write_text(base + " " * room)                   # control: exactly the window
    assert head.stat().st_size == limit
    assert importer.run(mem, export).layers["head"]["files"] == 1


@pytest.mark.parametrize("planted, shape", [
    (SECRET, "a secret"),
    ("- the front pin is 4471 — export, 2026-09-01\n", "a secret"),
    ("- Mira's SSN is 123-45-6789 — export, 2026-09-01\n", "an ID number"),
    ("- Mira's locker number is L123456789 — export, 2026-09-01\n", "an ID number"),
    ("- the ticket number is TKT0912345678 — export, 2026-09-01\n", "an ID number"),
    ("- Mira's passport number is X1234567 — export, 2026-09-01\n", "an ID number"),
    ("- the account is 123456789012 — export, 2026-09-01\n", "an ID number"),
])
def test_a_secret_or_id_shaped_line_refuses_the_whole_folder_and_is_never_echoed(
        mem, export, planted, shape):
    day = export / "memory" / "2026-09-21.md"
    day.write_text(day.read_text() + planted)

    reasons = _refused(mem, export)

    [why] = reasons
    assert why.startswith("memory/2026-09-21.md:4 reads like " + shape)
    secret_bit = planted.split(" — ")[0].split()[-1]
    assert secret_bit not in why
    assert not store.root().exists() or _tree() == {}, "a refused folder writes nothing at all"
    assert snapshot.list_snapshots() == []

    day.write_text(day.read_text().replace(planted, ""))      # control: the same folder without it
    assert importer.run(mem, export).layers["days"]["files"] == 2


def test_a_secret_in_prose_or_frontmatter_is_refused_too(mem, export):
    area = export / "memory" / "areas" / "home.md"
    area.write_text(area.read_text().replace("What is currently true about home.",
                                             "The api key is sk-live-abc123def456"))
    assert any("memory/areas/home.md:" in why for why in _refused(mem, export))


@pytest.mark.parametrize("line", [
    "- api_key = hunter2 — you, chat, 2026-09-21\n",
    "- client_secret = abc123 — you, chat, 2026-09-21\n",
    "- the key is sk-a1B2c3D4e5F6g7H8i9J0k1L2m3_N4o5P6q7 — you, chat, 2026-09-21\n",
    "- the key is sk-proj-a1B2c3D4e5F6g7H8i9J0k1-L2m3N4o5P6q7R8s9T0 — you, chat, 2026-09-21\n",
])
def test_a_lowercase_key_name_or_a_standalone_sk_key_refuses_the_folder(mem, export, line):
    day = export / "memory" / "2026-09-21.md"
    day.write_text(day.read_text() + line)

    [why] = _refused(mem, export)
    assert why.startswith("memory/2026-09-21.md:4 reads like a secret"), why
    assert line.split(" — ")[0].split()[-1] not in why, "the secret is never echoed"
    assert not store.root().exists() or _tree() == {}, "a refused folder writes nothing at all"


def test_lines_that_only_resemble_ids_are_not_refused(mem, export):
    day = export / "memory" / "2026-09-21.md"
    day.write_text(day.read_text() + "- Mira renews her passport in 2028 — you, chat, 2026-09-21\n"
                   "- the flat is on port 8080 of the lift panel, floor 12 — you, chat, 2026-09-21\n"
                   "- the dates 2026-09-20 2026-09-21 2026-09-22 are the trip — you, chat, 2026-09-21\n")
    assert importer.run(mem, export).layers["days"]["files"] == 2


def test_date_shaped_tokens_after_an_id_label_do_not_refuse_the_folder(mem, export):
    day = export / "memory" / "2026-09-21.md"
    day.write_text(day.read_text() + "- Mira's passport expires 202612 — you, chat, 2026-09-21\n"
                   "- the passport renewal is due 2026-12 — you, chat, 2026-09-21\n"
                   "- Mira's passport expires 20261215 — you, chat, 2026-09-21\n")
    assert importer.run(mem, export).layers["days"]["files"] == 2


@pytest.mark.parametrize("token", [
    "87654321",         # eight digits with no year in front: the shape a passport number has
    "123456",           # six digits, likewise
    "20261301",         # a year, but month 13
    "20260132",         # a year and a month, but day 32
    "2026-13-15",       # dashed, month 13
])
def test_a_digit_run_after_an_id_label_that_is_no_plausible_date_still_refuses_the_folder(
        mem, export, token):
    day = export / "memory" / "2026-09-21.md"
    before = day.read_text()
    day.write_text(before + f"- Mira's passport no {token} — you, chat, 2026-09-21\n")

    [why] = _refused(mem, export)

    assert why.startswith("memory/2026-09-21.md:4 reads like an ID number")
    assert token not in why
    assert not store.root().exists() or _tree() == {}, "a refused folder writes nothing at all"
    assert snapshot.list_snapshots() == []

    day.write_text(before + "- Mira's passport no 2026-12-15 — you, chat, 2026-09-21\n")  # control
    assert importer.run(mem, export).layers["days"]["files"] == 2


def test_a_commit_sha_is_not_an_id_number_but_a_long_digit_run_still_is(mem, export):
    sha_lines = "".join(
        f"- the pinned release commit is {sha} — you, chat, 2026-09-21\n" for sha in (
            "1234567890abcdef1234567890abcdef12345678", "a" * 10 + "123456789" + "b" * 21,
            "0123456789012345678901234567890123456789"[:38] + "ab", "9" * 12 + "f" + "1" * 27))
    day = export / "memory" / "2026-09-21.md"
    day.write_text(day.read_text() + sha_lines)
    assert importer.run(mem, export, apply=False).layers["days"]["files"] == 2

    day.write_text(day.read_text() + "- the account is 123456789012 — you, chat, 2026-09-21\n")
    assert any("an ID number" in why for why in _refused(mem, export))


def test_a_doubtful_label_in_the_export_survives_the_import_and_an_own_one_becomes_imported(
        mem, export):
    day = export / "memory" / "2026-09-21.md"
    day.write_text(day.read_text()
                   + "- the landlord emailed a new rent figure — [outside] mail, 2026-09-21\n"
                   + "- a derived summary of the lease — [tainted-derived] run, 2026-09-21\n"
                   + "- Mira keeps the spare key with Tomas — [own] chat, 2026-09-21\n")
    importer.run(mem, export)

    claims = {c.text: c for c in folder.claims("memory/2026-09-21.md")}
    assert claims["the landlord emailed a new rent figure"].lineage == lineage.OUTSIDE
    assert claims["a derived summary of the lease"].lineage == lineage.DERIVED
    assert claims["Mira keeps the spare key with Tomas"].lineage == lineage.IMPORTED
    text = (store.root() / "memory" / "2026-09-21.md").read_text()
    assert lineage.tainting_label_in(text) == lineage.DERIVED


def test_more_notes_than_import_files_is_refused_by_the_config_bound(mem, export, monkeypatch):
    live = caps_mod.caps()
    monkeypatch.setattr(caps_mod, "caps", lambda: {**live, "import_files": 3})
    assert any("memory.import_files is 3" in why for why in _refused(mem, export))
    monkeypatch.setattr(caps_mod, "caps", lambda: {**live, "import_files": 7})   # control: exactly the notes
    assert importer.run(mem, export).layers["areas"]["files"] == 3


def test_a_note_over_import_file_bytes_is_refused_and_a_non_utf8_one_too(mem, export, monkeypatch):
    live = caps_mod.caps()
    monkeypatch.setattr(caps_mod, "caps", lambda: {**live, "import_file_bytes": 400})
    assert any("memory/areas/money.md" in why and "import_file_bytes is 400" in why
               for why in _refused(mem, export))
    monkeypatch.setattr(caps_mod, "caps", lambda: live)
    (export / "memory" / "areas" / "home.md").write_bytes(b"- \xff\xfe broken \xe2\x80\n")
    assert any("home.md is not UTF-8" in why for why in _refused(mem, export))


def test_a_merged_head_past_memory_md_bytes_is_refused(mem, export, monkeypatch):
    live = caps_mod.caps()
    monkeypatch.setattr(caps_mod, "caps", lambda: {**live, "memory_md_bytes": 300})
    assert any("memory.memory_md_bytes is 300" in why for why in _refused(mem, export))


def test_a_new_head_counts_its_frontmatter_against_memory_md_bytes(mem, tmp_path, monkeypatch):
    source = tmp_path / "head"
    source.mkdir()
    block = "---\n" + "description: " + "x" * 80 + "\n---\n"
    (source / "MEMORY.md").write_text(block + "# MEMORY\n- a fact — export, 2026-09-01\n")
    live = caps_mod.caps()
    monkeypatch.setattr(caps_mod, "caps", lambda: {**live, "memory_md_bytes": 80})
    assert any("memory.memory_md_bytes is 80" in why for why in _refused(mem, source))
    assert _tree() == {}
    monkeypatch.setattr(caps_mod, "caps", lambda: live)   # control: inside the cap it is imported
    assert importer.run(mem, source).layers["head"]["files"] == 1


def test_imported_claims_do_not_taint_a_run_that_reads_them_but_rank_below_unlabeled():
    assert lineage.tainting_label_in("- x — [imported] export, 2026-09-01") == lineage.UNLABELED
    assert lineage.weakest([lineage.OWN, lineage.IMPORTED, lineage.UNLABELED]) == lineage.IMPORTED
    assert lineage.weakest([lineage.IMPORTED, lineage.OUTSIDE]) == lineage.OUTSIDE
    assert lineage.stamp("[own] you, chat, 2026-09-01", lineage.IMPORTED) == "[imported] you, chat, 2026-09-01"


def test_a_full_head_warns_that_new_head_claims_land_past_the_prompt_window(mem, export):
    cap = caps_mod.caps()["head_bytes"]
    write_note("MEMORY.md", "# MEMORY\n- Mira keeps a cactus on the sill — you, chat, 2026-08-01\n")
    quiet = importer.run(mem, export, apply=False)
    assert quiet.layers["head"]["added"] > 0 and quiet.head_note == ""

    filler = "".join(
        f"- standing head claim {i}: Mira keeps a household routine worth carrying every turn, "
        f"number {i} — you, chat, 2026-08-01\n" for i in range(60))
    write_note("MEMORY.md", "# MEMORY\n" + filler)
    assert len(store.resolve("MEMORY.md").read_bytes()) > cap

    dry = importer.run(mem, export, apply=False)
    assert dry.layers["head"]["added"] > 0
    assert str(cap) in dry.head_note and "past" in dry.head_note

    applied = importer.run(mem, export)
    assert applied.head_note == dry.head_note
    block, _ = retrieval.memory_block(mem, "", hits=False)
    assert "Mira drinks oolong tea and never coffee" not in block
