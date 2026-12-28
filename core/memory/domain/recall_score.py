"""Score a question list against ranked memory lines: the arithmetic `openassist memory import` reports.

Questions are a JSON list, `{"questions": [...]}` or `{"queries": [...]}`, of `{query, class, gold_path,
gold_text}`. A hit is gold when its path matches and the texts agree (case, spacing, a leading `- ` aside,
or one containing the other). p@1, MRR within `k`, and `in_the_k`. No disk here.
"""
from __future__ import annotations

import re
from typing import Any

__all__ = ["TOP_K", "CLASSES", "FIELDS", "NONE", "QuestionsError", "read_questions", "is_gold",
           "score"]

TOP_K = 3
CLASSES = ("exact", "paraphrase", "update", "negation", "distractor", "cross-topic", "staleness",
           "none")
FIELDS = ("query", "class", "gold_path", "gold_text")
NONE = "none"


class QuestionsError(ValueError):
    """The questions file is not a list (or a `questions` / `queries` list) in the shape above."""


def read_questions(raw: object, where: str) -> list[dict[str, Any]]:
    """The questions of a decoded questions file, `where` naming the file in a refusal."""
    # Presence decides: an empty `questions` list is refused, not a reason to read `queries`.
    if isinstance(raw, dict) and "questions" in raw:
        questions = raw["questions"]
    elif isinstance(raw, dict):
        questions = raw.get("queries")
    else:
        questions = raw
    if not isinstance(questions, list) or not questions:
        raise QuestionsError(f"{where}: expected a non-empty JSON list of questions")
    for i, q in enumerate(questions):
        need = FIELDS[:2] if isinstance(q, dict) and q.get("class") == NONE else FIELDS
        missing = [f for f in need if not isinstance(q, dict) or not str(q.get(f) or "").strip()]
        if missing:
            raise QuestionsError(f"{where}: question {i + 1} is missing {', '.join(missing)}")
    return questions


def _norm(text: str) -> str:
    text = re.sub(r"^\s*-\s+", "", text or "")
    return re.sub(r"\s+", " ", text).strip().casefold()


def is_gold(hit: dict[str, Any], question: dict[str, Any]) -> bool:
    if hit.get("path") != question["gold_path"]:
        return False
    got, want = _norm(hit.get("text", "")), _norm(question["gold_text"])
    return bool(got and want) and (got == want or got in want or want in got)


def score(questions: list[dict[str, Any]], ranked: list[list[dict[str, Any]]], k: int = TOP_K) -> dict[str, Any]:
    """p@1, MRR, `in_the_k`, pooled `precision` and `lines`, overall and per class, plus every miss.

    A `none` question is `clean` when nothing came back; its lines count against `all`'s precision."""
    by_class: dict[str, list[tuple[int, float, int, int, int]]] = {}
    misses = []
    for question, hits in zip(questions, ranked, strict=True):
        window = hits[:k]
        if question["class"] == NONE:
            by_class.setdefault(NONE, []).append((0, 0.0, 0, 0, len(window)))
            if window:
                misses.append({"class": NONE, "query": question["query"], "gold": None,
                               "rank": None, "top": f"{window[0]['path']}:{window[0]['line']}"})
            continue
        rank = next((i + 1 for i, hit in enumerate(window) if is_gold(hit, question)), None)
        by_class.setdefault(question["class"], []).append(
            (int(rank == 1), 1.0 / rank if rank else 0.0, int(rank is not None),
             sum(is_gold(hit, question) for hit in window), len(window)))
        if rank != 1:
            top = hits[0] if hits else None
            misses.append({"class": question["class"], "query": question["query"],
                           "gold": question["gold_path"], "rank": rank,
                           "top": f"{top['path']}:{top['line']}" if top else None})

    def summary(rows: list[tuple[int, float, int, int, int]], none: bool = False) -> dict[str, Any]:
        lines = sum(r[4] for r in rows)
        out = {"n": len(rows), "precision": sum(r[3] for r in rows) / lines if lines else None,
               "lines": lines}
        if none:
            return {**out, "clean": sum(r[4] == 0 for r in rows) / len(rows)}
        return {**out, "p_at_1": sum(r[0] for r in rows) / len(rows),
                "mrr": sum(r[1] for r in rows) / len(rows),
                "in_the_k": sum(r[2] for r in rows) / len(rows)}

    gold = [row for name, rows in by_class.items() if name != NONE for row in rows]
    every: dict[str, Any] = summary(gold) if gold else {"n": 0, "p_at_1": 0.0, "mrr": 0.0, "in_the_k": 0.0}
    returned = sum(r[4] for rows in by_class.values() for r in rows)
    right = sum(r[3] for rows in by_class.values() for r in rows)
    every.update(precision=right / returned if returned else None, lines=returned)
    return {"top_k": k, "all": every,
            "classes": {c: summary(rows, c == NONE) for c, rows in sorted(by_class.items())},
            "misses": misses}
