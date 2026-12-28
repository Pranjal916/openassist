"""SP4: the console's tokeniser and the sentinel's agree on 10,000 fuzzed strings and on every text of the
contract's vectors (`contracts/private-marks.md`)."""

from __future__ import annotations

import json
import os
import random
import shutil
import subprocess
from pathlib import Path

import pytest

from core.security import privatemarks

REPO = Path(__file__).resolve().parents[2]
VECTORS = json.loads((REPO / "contracts" / "private-marks.vectors.json").read_text(encoding="utf-8"))
#: Letters, digits, every kind of separator, accents, scripts, an emoji, a combining mark, a no-break space and a zero-width joiner.
PIECES = [*"abcxyzABCXYZ0123456789", " ", "\t", "\n", ".", "-", "_", "@", "'", "é", "Ü", "ñ", "ß", "İ", "中", "文", "\U0001f600",
          "́", " ", "‍", "Ａ", "﻿", "\u0000", "Amelia", "Sam Lee", "123-45-6789", "a.b@example.com"]


def _scalar(rng: random.Random) -> str:
    """Any code point from U+0020 up but a surrogate, which no UTF-8 text holds: the combining marks, Greek."""
    code = 0x20 + rng.randrange(0x110000 - 0x20 - 0x800)
    return chr(code + 0x800 if code >= 0xD800 else code)


def _fuzz(count: int) -> list[str]:
    rng = random.Random(20261112)
    return ["".join(rng.choice(PIECES) if rng.random() < 0.8 else _scalar(rng) for _ in range(rng.randint(0, 40))) for _ in range(count)]


def _go(path: Path) -> subprocess.CompletedProcess:
    return subprocess.run(["go", "test", "./internal/policy", "-run", "TestFuzzedStringsTokeniseLikeTheConsole", "-count=1", "-v"], cwd=REPO / "gateway", capture_output=True,
                          text=True, timeout=300, env={**os.environ, "PRIVATE_MARKS_FUZZ": str(path)})


@pytest.mark.skipif(shutil.which("go") is None, reason="the sentinel's side needs the Go toolchain")
def test_the_two_tokenisers_agree_on_ten_thousand_fuzzed_strings_and_the_vectors(tmp_path):
    texts = [*_fuzz(10_000), *(row["text"] for row in VECTORS["vectors"])]
    cases = [{"text": text, "tokens": [token.decode() for token in privatemarks.tokens(text)],
              "ids": [gram.decode() for cls, gram in privatemarks.grams("text", text, frozenset()) if cls == "i"]} for text in texts]
    assert sum(1 for case in cases if case["tokens"]) > 9_000, "the fuzz must mostly make tokens, or it agrees on nothing"
    assert sum(1 for case in cases if case["ids"]) > 500, "the fuzz must make ID values too, or the two sides agree on none"
    assert any(0x0300 <= ord(char) <= 0x2FFF for text in texts for char in text), "the fuzz must reach the combining marks, the scripts and the zero-width characters"
    agreed = tmp_path / "fuzz.json"
    agreed.write_text(json.dumps(cases), encoding="utf-8")
    done = _go(agreed)
    assert done.returncode == 0 and "--- PASS" in done.stdout and "SKIP" not in done.stdout, done.stdout + done.stderr
    first = next(case for case in cases if case["tokens"])
    first["tokens"][0] += "x"
    broken = tmp_path / "broken.json"
    broken.write_text(json.dumps(cases), encoding="utf-8")
    assert _go(broken).returncode != 0, "a token the console did not make must fail the Go side"
