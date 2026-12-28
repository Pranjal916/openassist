"""Search keys written at save time: other words an owner's claim may be found by.

After nightly curation the jobs model is asked for up to `MAX_KEYS` short phrasings per new `[own]` claim,
and those that pass go to the note's sidecar (`.keys/<note>.json`), indexed by claim id; the note stays the
owner's words. A key may not carry a new fact (`allowed`): it shares a content word, adds at most
`NEW_WORDS` others, no number, no capitalised word or name, nothing secret-shaped. Only `[own]` claims and
never a sealed area's, since the jobs model may be a cloud one. Each pass prunes stale sidecars first.
"""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Collection, Iterable
from dataclasses import dataclass, field
from typing import Protocol

from core.memory import ports
from core.memory.app import curate as curate_mod
from core.memory.app import proposal
from core.memory.app import spacescope
from core.memory.domain import claimtext
from core.memory.domain import lineage as lineage_mod

__all__ = ["names_in", "prune", "MAX_KEYS", "NEW_WORDS", "BATCH", "PER_RUN", "QUESTION_WORDS", "KeyStore", "Keyed", "allowed",
           "candidates", "write_keys"]

#: The most keys one claim keeps.
MAX_KEYS = 3
#: The most content words a key may add that its claim does not say: room for a synonym, not for a fact.
NEW_WORDS = 2
#: Claims per ask, and the most one run asks about (newest first; the rest wait for the next night).
BATCH = 12
PER_RUN = 48
#: Words a question is asked with, which a key may add freely: none of them is a fact.
QUESTION_WORDS = frozenset([
    "what", "whats", "where", "when", "who", "whom", "whose", "which", "why", "how", "does", "do", "did", "done",
    "is", "are", "was", "my", "me", "mine", "i", "we", "our", "us", "you", "your", "about", "name", "kind", "much",
    "many", "any", "some", "this", "there", "can", "should", "would", "will", "get", "got", "now", "still", "ever",
    "again", "much", "long", "often", "time", "day", "date"])
_FIGURE = re.compile(r"\d")
_CAPITAL = re.compile(r"\b[A-Z][A-Za-z]+")
#: A capitalised word inside a sentence (not its first): how a claim's text spells a name.
_NAME_IN_TEXT = re.compile(r"(?<![.?!]\s)(?<!^)\b[A-Z][a-z]+")


class KeyStore(Protocol):
    """Where a note's keys are kept (`core.memory.adapters.keyfile`)."""

    def read(self, note: str) -> dict[str, list[str]]: ...

    def write(self, conn: sqlite3.Connection | None, note: str, keys: dict[str, list[str]], *,
              trace_id: str) -> str: ...

    def notes(self) -> list[str]: ...

    def remove(self, conn: sqlite3.Connection | None, note: str, *, trace_id: str) -> str: ...


@dataclass
class Keyed:
    """What one keys pass did."""

    claims: int = 0
    keys: int = 0
    refused: int = 0
    why: str = ""
    failed: str = ""
    audit_ids: list[str] = field(default_factory=list)

    def summary(self) -> str:
        if self.why:
            return self.why
        said = f"wrote {self.keys} search key(s) for {self.claims} claim(s)"
        return said + (f", refused {self.refused}" if self.refused else "")


def names_in(texts: Iterable[str]) -> frozenset[str]:
    """The words the folder spells as names (capitalised inside a sentence), casefolded: a key may not bring one in, in any case."""
    return frozenset(n.casefold() for text in texts for n in _NAME_IN_TEXT.findall(text or ""))


def allowed(key: str, claim: str, names: Collection[str] = frozenset()) -> bool:
    """May `key` be indexed for `claim`? A key adding one of the folder's `names`, or any capitalised word, is refused."""
    key = " ".join(str(key or "").split())
    if len(key) < 3 or curate_mod.is_sensitive(key):
        return False
    if not claimtext.words(key) & claimtext.words(claim) and claimtext.content_share(key, claim) == 0.0:
        return False
    added = [w for w in claimtext.novel_words(key, claim) if w not in QUESTION_WORDS]
    if len(added) > NEW_WORDS or any(_FIGURE.search(w) for w in added):
        return False
    capitalised = {n.casefold() for n in _CAPITAL.findall(key)}
    return not any(w in names or w in capitalised for w in added)


def candidates(conn: sqlite3.Connection, store: KeyStore, *, limit: int = PER_RUN, sealed: Collection[str] = ()) -> list[dict]:
    """Live `[own]` claims with no keys yet, newest first; never a sealed area's (the model may be a cloud one)."""
    rows = conn.execute(
        "SELECT path, claim_id, text, source, area FROM claims WHERE struck = 0 AND claim_id != '' "
        "ORDER BY COALESCE(day, '') DESC, path, line_no").fetchall()
    shut = {a.casefold() for a in sealed}
    held: dict[str, dict[str, list[str]]] = {}
    out: list[dict] = []
    for path, claim_id, text, source, area in rows:
        if lineage_mod.of(source or "") != lineage_mod.OWN or (area or "").casefold() in shut:
            continue
        if claim_id in held.setdefault(path, store.read(path)):
            continue
        out.append({"path": path, "claim_id": claim_id, "text": text})
        if len(out) >= limit:
            break
    return out


def prune(conn: sqlite3.Connection, store: KeyStore, *, trace_id: str) -> int:
    """Trim each sidecar to its note's live claims (a gone note loses its sidecar); how many were rewritten or removed."""
    live: dict[str, set[str]] = {}
    for path, claim_id in conn.execute("SELECT path, claim_id FROM claims WHERE struck = 0 AND claim_id != ''"):
        live.setdefault(path, set()).add(claim_id)
    changed = 0
    for note in store.notes():
        held = store.read(note)
        kept = {cid: keys for cid, keys in held.items() if cid in live.get(note, set())}
        if note not in live:
            store.remove(conn, note, trace_id=trace_id)
            changed += 1
        elif kept != held:
            store.write(conn, note, kept, trace_id=trace_id)
            changed += 1
    return changed


def _batches(items: list[dict], size: int) -> Iterable[list[dict]]:
    for start in range(0, len(items), size):
        yield items[start:start + size]


def write_keys(conn: sqlite3.Connection, *, trace_id: str, asker: ports.Asker | None, store: KeyStore,
               limit: int = PER_RUN) -> Keyed:
    """Ask keys for claims with none and write the allowed ones, one sidecar write per note; no usable key is `[]`."""
    done = Keyed()
    prune(conn, store, trace_id=trace_id)
    try:
        sealed = spacescope.sealed_areas(conn)
    except sqlite3.Error as exc:
        done.why = f"no keys written: which areas are sealed could not be read ({exc})"
        return done
    todo = candidates(conn, store, limit=limit, sealed=sealed)
    if not todo:
        done.why = "no new claim to write keys for"
        return done
    if asker is None:
        done.why = "no keys written: no local model"
        return done
    system, refused = curate_mod.recipe("keys")
    if refused:
        done.why = refused
        return done
    system = system.replace("{max_keys}", str(MAX_KEYS))
    names = names_in(r[0] for r in conn.execute("SELECT text FROM claims WHERE struck = 0"))
    found: dict[str, dict[str, list[str]]] = {}
    for batch in _batches(todo, BATCH):
        listing = "\n".join(f"C{i}: {c['text']}" for i, c in enumerate(batch, start=1))
        plan, failure = asker.ask("keys", system, listing)
        items = curate_mod.usable_list(plan.get("keys")) if plan is not None else None
        if failure or items is None:
            # One unusable answer costs its batch, not the night: the rest are still asked, and these claims are asked again next time.
            done.failed = failure or proposal.UNUSABLE["keys"]
            continue
        by_id = {f"C{i}": c for i, c in enumerate(batch, start=1)}
        for claim in batch:
            found.setdefault(claim["path"], {})[claim["claim_id"]] = []
        for item in items:
            item = item if isinstance(item, dict) else {}
            claim = by_id.get(str(item.get("claim") or ""))
            if claim is None:
                continue
            kept: list[str] = found[claim["path"]][claim["claim_id"]]
            for key in item.get("keys") or []:
                key = " ".join(str(key).split())
                if len(kept) < MAX_KEYS and key.casefold() != claim["text"].casefold() and allowed(key, claim["text"], names) \
                        and key.casefold() not in {k.casefold() for k in kept}:
                    kept.append(key)
                else:
                    done.refused += 1
    for path, new in found.items():
        merged = {**store.read(path), **new}
        done.audit_ids.append(store.write(conn, path, merged, trace_id=trace_id))
        done.claims += len(new)
        done.keys += sum(len(k) for k in new.values())
    return done
