"""Write the memory bench fixture's search-key sidecars with a local model: `python tools/bench/fixture_keys.py`.

The keys pass (`core.memory.app.keys`) runs over a copy of `tests/fixtures/memory-bench/memory` exactly as the
nightly job would, with the bundled `keys` prompt and the same `allowed` filter, asked of an OpenAI-compatible
endpoint (Ollama by default) through the official SDK. The sidecars it wrote are copied back into the fixture, so
`make check` and the bench read committed keys and never call a model. The model is shown claims only, never the
bench's questions. Run again after the fixture's claims change; a claim that already has keys is not asked about.
"""

from __future__ import annotations

import argparse
import os
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

FIXTURE = ROOT / "tests" / "fixtures" / "memory-bench" / "memory"


class OpenAICompatibleAsker:
    """`ask(kind, system, user)` against an OpenAI-compatible endpoint, the answer checked like the jobs' asker's."""

    def __init__(self, endpoint: str, model: str) -> None:
        from openai import OpenAI

        self.client, self.model = OpenAI(base_url=endpoint, api_key="unused", timeout=900.0, max_retries=1), model

    def ask(self, kind: str, system: str, user: str):
        from core.memory.adapters import asker as asker_mod
        from core.memory.app import proposal

        answer = self.client.chat.completions.create(
            model=self.model, temperature=0.0, max_tokens=1024,
            messages=[{"role": "system", "content": system}, {"role": "user", "content": user}])
        parsed = proposal.parse_json_object(answer.choices[0].message.content or "")
        if parsed is None:
            return None, proposal.UNUSABLE[kind]
        return proposal.check(kind, parsed, asker_mod.bounds())


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--endpoint", default="http://localhost:11434/v1")
    parser.add_argument("--model", default="qwen3:30b-a3b-instruct-2507-q4_K_M")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as scratch:
        folder = Path(scratch) / "memory"
        shutil.copytree(FIXTURE, folder)
        os.environ.update(OPENASSIST_MEMORY_DIR=str(folder), OPENASSIST_DATA_DIR=str(Path(scratch) / "data"))
        from core.db import migrate
        from core.memory.adapters import index, keyfile
        from core.memory.app import keys

        conn = migrate.connect(Path(scratch) / "keys.db")
        migrate.migrate(conn)
        index.reindex(conn)
        asker = OpenAICompatibleAsker(args.endpoint, args.model)
        total = keys.Keyed()
        while True:
            done = keys.write_keys(conn, trace_id="fixture-keys", asker=asker, store=keyfile)
            if done.failed:
                print(done.failed, flush=True)
            if done.why or not done.claims:
                print(done.why or "done")
                break
            total.claims, total.keys, total.refused = (total.claims + done.claims, total.keys + done.keys,
                                                       total.refused + done.refused)
            print(f"{total.claims} claims, {total.keys} keys, {total.refused} refused", flush=True)
        made = folder / keyfile.KEYS_DIR
        if made.is_dir():
            shutil.rmtree(FIXTURE / keyfile.KEYS_DIR, ignore_errors=True)
            shutil.copytree(made, FIXTURE / keyfile.KEYS_DIR)
        print(total.summary())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
