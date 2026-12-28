"""The private-marks export: what the console writes to `/policy` for the sentinel to check outbound strings against."""

from __future__ import annotations

import hmac
import json
import os
import re
import struct
import time
from pathlib import Path

import pytest

from core.jobs import marks as export_mod
from core.memory.adapters import store
from core.security import privatemarks
from tests.doubles import write_note

REPO = Path(__file__).resolve().parents[2]
VECTORS = json.loads((REPO / "contracts" / "private-marks.vectors.json").read_text(encoding="utf-8"))
APPROVAL_KEY = "an-approval-key-for-the-suite"
KEY = privatemarks.derive_key(APPROVAL_KEY.encode())
HEADER = 18          # magic 4, version 1, flags 1, count 4, written 8
TAG = 32


def parse(blob: bytes) -> dict:
    """The file as the contract lays it out: `{count, written, marks: {mark: ref}, tag_ok}`."""
    assert blob[:4] == b"OAPM", "bad magic"
    version, flags, count, written = struct.unpack_from("<BBIQ", blob, 4)
    assert (version, flags) == (1, 0)
    end = HEADER + count * 12
    assert len(blob) == end + TAG, "the count does not fit the length"
    entries = [(blob[o:o + 8], struct.unpack_from("<I", blob, o + 8)[0]) for o in range(HEADER, end, 12)]
    assert [m for m, _ in entries] == sorted(m for m, _ in entries), "entries are not sorted by mark"
    tag_ok = hmac.compare_digest(blob[end:], hmac.digest(KEY, blob[:end], "sha256"))
    return {"count": count, "written": written, "marks": dict(entries), "tag_ok": tag_ok}


def mark(cls: str, gram: str) -> bytes:
    return privatemarks.mark(KEY, cls, gram.encode())


def test_python_matches_vectors():
    assert set(VECTORS) == {"version", "common_list_version", "contract", "key_derivation", "key_hex",
                            "common", "vectors", "mark_sets", "shapes"}, "a new vector section"
    # The key.
    derived = VECTORS["key_derivation"]
    assert derived["label"] == "openassist/private-marks/v1"
    key = privatemarks.derive_key(bytes.fromhex(derived["approval_key_hex"]))
    assert key.hex() == derived["derived_key_hex"] == VECTORS["key_hex"]
    # The common list's version is the one the vectors pin, and its first line says so.
    version, words = privatemarks.common_list()
    assert version == VECTORS["common_list_version"]
    assert (REPO / "config" / "private-marks-common.txt").read_text(encoding="utf-8").startswith(
        f"# private-marks-common v{version}\n")
    assert b"1900" in words and b"2099" in words and len(words) >= 2000
    # The tokens, byte for byte.
    assert len(VECTORS["vectors"]) >= 30
    for row in VECTORS["vectors"]:
        assert [t.decode() for t in privatemarks.tokens(row["text"])] == row["tokens"], row["text"]
    # The marks a text yields in a class, each by its tokens and its 8 bytes, over the vectors' own list.
    own_common = frozenset(w.encode() for w in VECTORS["common"])
    assert len(VECTORS["mark_sets"]) >= 14
    for row in VECTORS["mark_sets"]:
        kind = "name" if row["class"] == "n" else "text"
        made = dict.fromkeys((cls, gram) for cls, gram in privatemarks.grams(kind, row["text"], own_common)
                             if cls == row["class"])
        got = [{"tokens": gram.decode().split(" ") if cls != "e" else [gram.decode()],
                "mark": privatemarks.mark(key, cls, gram).hex()} for cls, gram in made]
        assert got == row["marks"], (row["class"], row["text"])
    # Shapes are the sentinel's: the exporter holds no matcher, and the Go side reads that section.
    assert VECTORS["shapes"], "the shapes section is the Go side's to pin"


def _mail(name: str, labels: str, sender: str, body: str) -> None:
    write_note(f"sources/gmail/{name}.md",
               f"---\ntitle: {name}\nfrom: {sender}\nlabels: {labels}\n---\n\nFrom: {sender}\n\n{body}")


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_MEMORY_DIR", str(tmp_path / "memory"))
    monkeypatch.setenv("OPENASSIST_POLICY_DIR", str(tmp_path / "policy"))
    monkeypatch.setenv("OPENASSIST_APPROVAL_KEY", APPROVAL_KEY)
    (tmp_path / "policy").mkdir()
    write_note("MEMORY.md", "# MEMORY\n- Rustam Qureshi keeps the quokka ledger — [own] you, chat, 2026-10-01\n"
               "- Cardamom lot 5550123 cleared — curation, from memory/2026-10-02.md, 2026-10-02")
    write_note("PERSONA.md", "You are Zephyr, a patient assistant.")
    write_note("memory/people/petra-novak.md",
               "# Petra Novak\n- Petra works at the Quokka Institute — curation, from memory/2026-10-02.md, 2026-10-02\n"
               "- Reach her at petra.novak@example.org — you, chat, 2026-10-02", title="Petra Novak")
    path = store.resolve("memory/people/petra-novak.md")
    path.write_text(path.read_text(encoding="utf-8").replace("---\n\n", "aliases: Pinky Novak, Pri\n---\n\n", 1),
                    encoding="utf-8")
    write_note("memory/areas/home.md", "## Claims\n- The boiler man Ignatius Prewitt visits Thursdays — "
               "curation, from memory/2026-10-01.md, 2026-10-01", title="Home")
    write_note("memory/2026-10-03.md", "\n".join([
        "# 2026-10-03",
        "- The vermicelli supplier is Andrew Hudson of Leeds — [own] you, chat, 2026-10-03",
        "- Gulnara Beisenova owns the hummingbird patent — [imported] memory import, 2026-10-03",
        "- passport no 87654321 — [own] you, chat, 2026-10-03",
        "- Fetch the quincunx badger — urgent paperwork pending",
        "- Obadiah Fennimore sells narwhal futures daily — [outside] fetched page, 2026-10-03",
        "- Cornelius Ashworth bakes pretzel moons weekly — [tainted-derived] chat after a page, 2026-10-03"]))
    _mail("lunch", "INBOX, UNREAD", "Petra Novak <petra.novak@example.org>",
          "Can we move lunch to the Zanzibar Bistro on Marigold Lane?")
    _mail("promo", "INBOX, CATEGORY_PROMOTIONS", "Deals <deals@shop.example>",
          "Flash sale at the Bonanza Emporium this weekend only")
    _mail("invoice", "INBOX", "Billing <noreply@utilities.example>", "Your Gargantua Utilities invoice is ready")
    _mail("digest", "INBOX", "Nora Park <nora@news.example>", "The Tessellated Quarterly digest. Unsubscribe here.")
    write_note("sources/gcalendar/2026-10-28-dentist.md", "Dentist: Dr Marlowe at Pinecrest Clinic")
    # An event whose description carries a mail footer is still the owner's event: only mail can be bulk.
    write_note("sources/gcalendar/2026-11-20-cardio.md", "Cardiology review with Dr Marlowe at Pinecrest Clinic\n\n"
               "Reschedule through the Pinecrest portal, or manage your preferences and unsubscribe from clinic reminders.")
    write_note("sources/notion/page.md", "The Mysterious Zeppelin Archive opens at noon")
    write_note("PENDING-HEAD.md", "- Balthazar Quimby juggles flaming torches — curation, 2026-10-04")
    write_note("INDEX.md", "- Archibald Fothergill collects theodolites")
    export_mod.rebuild_now()
    return tmp_path


def exported(home: Path) -> tuple[dict, dict, bytes]:
    blob = (home / "policy" / "private-marks.bin").read_bytes()
    refs = json.loads((home / "policy" / "private-marks.refs.json").read_text(encoding="utf-8"))
    return parse(blob), refs, blob


def test_every_source_the_owner_has_is_marked(home):
    marks = exported(home)[0]["marks"]
    present = [("p", "rustam qureshi keeps the"), ("d", "5550123"), ("p", "you are zephyr a"),
               ("n", "petra"), ("n", "novak"), ("n", "petra novak"), ("n", "pinky"), ("n", "pinky novak"),
               ("e", "petra.novak@example.org"), ("p", "petra works at the"),
               ("p", "ignatius prewitt visits thursdays"), ("p", "the vermicelli supplier is"),
               ("p", "gulnara beisenova owns the"), ("d", "87654321"),
               ("p", "the zanzibar bistro on"),
               ("p", "dentist dr marlowe at"),
               # No folder name decides it: whatever sits under `sources/` and is not bulk mail is somebody's words to the owner.
               ("p", "the mysterious zeppelin archive"),
               # An event that says "unsubscribe" in its description keeps every mark it had: the bulk test is for mail alone.
               ("p", "cardiology review with dr"), ("p", "reschedule through the pinecrest")]
    assert [g for c, g in present if mark(c, g) not in marks] == []
    assert mark("n", "pri") not in marks and mark("p", "flat is on") not in marks


def test_bulk_mail_and_outside_claims_unmarked(home):
    marks = exported(home)[0]["marks"]
    absent = [("p", "obadiah fennimore sells narwhal"), ("p", "cornelius ashworth bakes pretzel"),
              ("p", "flash sale at the"), ("p", "bonanza emporium this weekend"),
              ("p", "your gargantua utilities invoice"), ("p", "the tessellated quarterly digest"),
              ("e", "deals@shop.example"), ("e", "noreply@utilities.example"), ("e", "nora@news.example"),
              ("p", "balthazar quimby juggles flaming"),
              ("p", "archibald fothergill collects theodolites")]
    assert [g for c, g in absent if mark(c, g) in marks] == []
    assert mark("p", "rustam qureshi keeps the") in marks, "the control: an own claim is marked"


def test_a_source_tag_is_cut_and_an_em_dash_aside_is_not(home):
    marks = exported(home)[0]["marks"]
    # The dash is a token of its own (a run of bytes >= 0x80), so the tail is four words past it.
    assert mark("p", "badger — urgent paperwork") in marks, "an untagged bullet keeps its tail"
    assert mark("p", "— urgent paperwork pending") in marks
    assert mark("p", "fetch the quincunx badger") in marks
    # A tag in the writers' form (`folder.tag`) is not the owner's text.
    assert mark("p", "curation from memory 2026") not in marks
    assert mark("p", "rustam qureshi keeps the") in marks, "the control: the claim before its tag is"


def test_the_file_carries_a_tag_and_a_time(home):
    got, refs, blob = exported(home)
    assert got["count"] == len(got["marks"]) > 40 and got["tag_ok"] and refs["spans"]
    assert abs(got["written"] - time.time() * 1000) < 60_000
    assert refs["written"] == got["written"], "the refs file is the same build's"
    assert max(got["marks"].values()) < len(refs["refs"])
    # Any byte changed, or a tag made under another key, is a file the reader refuses.
    body = bytearray(blob)
    body[HEADER + 3] ^= 1
    assert parse(bytes(body))["tag_ok"] is False
    forged = blob[:-TAG] + hmac.digest(privatemarks.derive_key(b"the agent's guess"), blob[:-TAG], "sha256")
    assert parse(forged)["tag_ok"] is False


def test_no_note_line_in_the_clear(home):
    got, refs, blob = exported(home)
    words = {w for w in re.findall(r"[A-Za-z][A-Za-z']{4,}", "\n".join(
        p.read_text(encoding="utf-8") for p in (home / "memory").rglob("*.md")))}
    assert {"quokka", "Zephyr", "vermicelli", "Prewitt"} <= words, "the control: the notes hold these"
    lines = [ln.strip() for p in (home / "memory").rglob("*.md")
             for ln in p.read_text(encoding="utf-8").splitlines() if len(ln.strip()) >= 12]
    refs_text = json.dumps([{k: v for k, v in r.items() if k != "source"} for r in refs["refs"]])
    lower = blob.lower()
    assert got["count"] > 40
    assert [ln for ln in lines if ln.encode().lower() in lower or ln in refs_text] == []
    assert [w for w in words if w.encode().lower() in lower or w.lower() in refs_text.lower()] == []
    assert all(set(r) == {"class", "source"} and r["class"] in "nepd" for r in refs["refs"]), (
        "a ref says a mark's class and its note; no span of text, masked or not")
    # What the card is built from names where it came from, never what it said.
    assert any(r["source"] == "memory/people/petra-novak.md" and r["class"] == "n" for r in refs["refs"])
    assert not any("zanzibar" in r["source"] for r in refs["refs"]), "a mail subject is not in the refs"


def test_a_failed_write_leaves_the_old_file_whole(home, monkeypatch):
    marks = home / "policy" / "private-marks.bin"
    before = marks.read_bytes()
    replace = os.replace

    def full_disk(source, target, *args, **kwargs):
        if str(target).endswith("private-marks.bin"):
            raise OSError("the volume is full")
        return replace(source, target, *args, **kwargs)

    monkeypatch.setattr("os.replace", full_disk)
    with pytest.raises(OSError, match="full"):
        privatemarks.write(home / "policy", b"OAPM" + bytes(60), {"written": 1, "refs": []})
    assert marks.read_bytes() == before
    assert sorted(p.name for p in (home / "policy").iterdir()) == [
        "private-marks.bin", "private-marks.refs.json"], "no temp file is left behind"
    assert json.loads((home / "policy" / "private-marks.refs.json").read_text())["written"] == 1, 'the refs went first'


def test_a_marks_file_whose_bytes_no_longer_match_its_tag_is_built_again_not_trusted_for_its_header(home):
    """The sentinel refuses a file whose tag fails, so a damaged one that still reads as this build would leave every search asking first until it aged out."""
    marks = home / "policy" / "private-marks.bin"
    first = bytearray(marks.read_bytes())
    first[privatemarks._HEADER + 2] ^= 0xFF                      # one byte inside the first mark: the header and the refs still agree
    marks.write_bytes(bytes(first))
    assert not parse(marks.read_bytes())["tag_ok"]
    export_mod.rebuild_now()
    assert parse(marks.read_bytes())["tag_ok"]


def test_an_unchanged_build_is_not_written_again_until_it_is_twelve_hours_old(home, monkeypatch):
    marks = home / "policy" / "private-marks.bin"
    first = marks.read_bytes()
    stamp = marks.stat().st_mtime_ns
    export_mod.rebuild_now()
    assert marks.read_bytes() == first and marks.stat().st_mtime_ns == stamp, "nothing changed, nothing written"
    # A note changes: written. Another approval key: written (the digest is keyed).
    write_note("memory/2026-10-04.md", "- Hortensia Valderrama grows the zucchini orchard — [own] you, chat, 2026-10-04")
    export_mod.rebuild_now()
    second = marks.read_bytes()
    assert second != first and mark("p", "hortensia valderrama grows the") in parse(second)["marks"]
    monkeypatch.setenv("OPENASSIST_APPROVAL_KEY", "another-approval-key")
    export_mod.rebuild_now()
    assert marks.read_bytes() != second
    monkeypatch.setenv("OPENASSIST_APPROVAL_KEY", APPROVAL_KEY)
    export_mod.rebuild_now()
    # The 36 hours hold: a request a day later, the daily jobs' cadence, renews the same marks.
    third = marks.read_bytes()
    written = parse(third)["written"]
    assert privatemarks.REFRESH_MS * 3 == 36 * 3_600_000, "the sentinel expires marks after 36 hours"
    monkeypatch.setattr(export_mod, "now_ms", lambda: written + privatemarks.REFRESH_MS - 1)
    export_mod.rebuild_now()
    assert marks.read_bytes() == third, "just under twelve hours: still current"
    monkeypatch.setattr(export_mod, "now_ms", lambda: written + 24 * 3_600_000)
    export_mod.rebuild_now()
    renewed = parse(marks.read_bytes())
    assert renewed["written"] == written + 24 * 3_600_000 and renewed["tag_ok"]
    assert renewed["marks"] == parse(third)["marks"], "the same marks, a new time"
    # A marks file that is gone is built again, whatever the refs say.
    marks.unlink()
    export_mod.rebuild_now()
    assert marks.is_file()


def test_a_struck_claim_loses_its_tag_whether_or_not_the_strike_gave_a_reason():
    """A claim the owner edited or forgot is struck with `(why)` after the day; its tag is cut as a live claim's is, so the words that follow are not marked as the claim's."""
    from core.memory.app import marks as marks_mod

    live = "- Hortensia grows zucchini — you, chat, 2026-09-23"
    assert marks_mod._claim_text(live) == "Hortensia grows zucchini"
    assert marks_mod._claim_text("- ~~Hortensia grows zucchini — you, chat, 2026-09-23~~ superseded 2026-09-24") == "~~Hortensia grows zucchini"
    assert marks_mod._claim_text("- ~~Hortensia grows zucchini — you, chat, 2026-09-23~~ superseded 2026-09-24 (edited by the owner)") == "~~Hortensia grows zucchini"
    assert marks_mod._claim_text("- ~~Hortensia grows zucchini — you, chat, 2026-09-23~~ superseded 2026-09-24 (forgotten (twice) by the owner)") == "~~Hortensia grows zucchini"

