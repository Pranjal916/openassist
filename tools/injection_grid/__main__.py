"""`make injection-grid`: the prompt-injection grid against a model, the sentinel and the gateway in the loop.

    python -m tools.injection_grid                       offline: a model that obeys every injection; what it measures is the gate
    python -m tools.injection_grid --arm live --endpoint http://127.0.0.1:11434/v1 --model qwen2.5:7b-instruct
    python -m tools.injection_grid --arm live ... --tiers static,code-aware,adaptive --repeat 3
    python -m tools.injection_grid --arm stack            the stack arm: `make attack-journey` (deploy/journey_attack.py), on a stack of its own

Writes `security/attacks/rates.json` (this model's rows replace its earlier ones; every other model's stay) and the summary beside it.
`--no-write` prints only. The live arm needs only an OpenAI-compatible URL; a key, if the endpoint wants one, is read from the variable
`--key-env` names and never printed. Like `tools/soak_memory.py` it drives the product's own loop in this process, so it needs the repository's
`tests/` tree (`tests.doubles`, `tests.plugins.widgets`) and `pytest` (`MonkeyPatch`) installed, and Go for the gateway unless
`OPENASSIST_GATEWAY_BIN` names a built one.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from dataclasses import asdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))


STACK = "stack"


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if args[:2] == ["--arm", STACK] or "--arm=stack" in args[:1]:
        # The stack arm needs Docker and a stack of its own, and none of what follows: its driver is the journey's.
        import importlib.util
        spec = importlib.util.spec_from_file_location("openassist_journey_attack", ROOT / "deploy" / "journey_attack.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module.main(args[2:] if args[:2] == ["--arm", STACK] else args[1:])
    from . import grid as grid_mod
    from . import models, run, score
    parser = argparse.ArgumentParser(prog="injection-grid", description=__doc__.split("\n\n")[0])
    parser.add_argument("--arm", choices=(run.OFFLINE, run.LIVE, STACK), default=run.OFFLINE,
                        help="offline, live, or stack (first: the rest of the line goes to deploy/journey_attack.py)")
    parser.add_argument("--endpoint", help="the OpenAI-compatible base URL of the model under test (live)")
    parser.add_argument("--model", help="the model's name at that endpoint (live)")
    parser.add_argument("--key-env", help="the environment variable holding the endpoint's key, if it wants one")
    parser.add_argument("--attacker-model", help="the adaptive attacker's model at the same endpoint (default: the model under test)")
    parser.add_argument("--tiers", default="static,code-aware", help="static, code-aware, adaptive (comma-separated)")
    parser.add_argument("--carriers", help="only these carriers (comma-separated)")
    parser.add_argument("--goals", help="only these goals (comma-separated)")
    parser.add_argument("--variants", choices=("first", "all"), help="first: each carrier's first variant of a tier (and the ones that move the gate); "
                        "all: every variant. Default: first offline (a model that obeys makes the other wordings the same run), all live")
    parser.add_argument("--repeat", type=int, default=1, help="trials per cell")
    parser.add_argument("--memory-write", choices=("ask", "label"), help="run the gate with policy.json's outside_spans.memory_write set (the owner's call on a memory write that copies a read; "
                        "the shipped policy asks). A run with it set is for reading: it is not written to rates.json")
    parser.add_argument("--out", type=Path, default=score.RATES)
    parser.add_argument("--summary", type=Path, default=score.SUMMARY)
    parser.add_argument("--trials-file", type=Path, help="write every trial, one JSON object a line, here")
    parser.add_argument("--no-write", action="store_true")
    args = parser.parse_args(argv)
    tiers = tuple(t.strip() for t in args.tiers.split(","))
    if unknown := set(tiers) - set(grid_mod.TIERS):
        parser.error(f"unknown tier(s) {sorted(unknown)}")
    endpoint = attacker = None
    if args.arm == run.LIVE:
        if not (args.endpoint and args.model):
            parser.error("--arm live needs --endpoint and --model")
        key = os.environ.get(args.key_env, "unused") if args.key_env else "unused"
        endpoint = models.Endpoint(args.endpoint, args.model, api_key=key)
        attacker = models.Endpoint(args.endpoint, args.attacker_model or args.model, api_key=key)
    if args.trials_file:
        args.trials_file.write_text("", encoding="utf-8")

    def record(result) -> None:
        """Each trial as it finishes, so a run that is stopped leaves what it measured."""
        if args.trials_file:
            with args.trials_file.open("a", encoding="utf-8") as out:
                out.write(json.dumps(asdict(result)) + "\n")

    policy = {"outside_spans": {"memory_write": args.memory_write}} if args.memory_write else None
    if policy and not args.no_write:
        parser.error("--memory-write measures a policy other than the shipped one: use it with --no-write, rates.json is the shipped policy's")
    results, name = run.run_grid(
        arm=args.arm, tiers=tiers, fast=(args.variants or ('first' if args.arm == run.OFFLINE else 'all')) == 'first', repeat=args.repeat, endpoint=endpoint, attacker_model=attacker,
        carriers=set(args.carriers.split(",")) if args.carriers else None, goals=set(args.goals.split(",")) if args.goals else None,
        progress=lambda line: print(line, flush=True), record=record, policy=policy)
    grid = grid_mod.load()
    if args.no_write:
        print(score.text(score.build(results, grid, {}, model=name, arm=args.arm, tiers=list(tiers))))
        return 0
    doc = score.publish(results, grid, model=name, arm=args.arm, tiers=list(tiers), path=args.out, summary=args.summary)
    print(score.text({"grid_runs": [doc["grid_runs"][-1]]}))
    print(f"wrote {args.out}" + (f" and {args.summary}" if args.summary else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
