"""Run the fixed pipeline and the LangGraph agent on the same packages and diff their outputs.

    python scripts/parity_check.py [--split all] [--backend replay]

With the policy planner the two must agree exactly (record, provenance, decision, review
reasons, summary, model requests). Exit 1 on any difference.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from evals.run import list_packages  # noqa: E402


def _view(res) -> dict:
    d = json.loads(res.model_dump_json(exclude={"pipeline", "timings_ms", "agent"}))
    d["llm_calls"] = [(c["task"], c["source"]) for c in d["llm_calls"]]
    return d


def _one(args: tuple[str, str]) -> tuple[str, list[str]]:
    pkg, backend = Path(args[0]), args[1]
    from submitiq.pipeline import build_pipeline
    a = _view(build_pipeline("final", backend).run(pkg))
    b = _view(build_pipeline("langgraph", backend).run(pkg))
    diffs = [k for k in a if a[k] != b.get(k)]
    return pkg.name, diffs


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--split", default="all")
    ap.add_argument("--backend", default="replay")
    args = ap.parse_args()
    os.environ.setdefault("SUBMITIQ_PLANNER", "policy")
    pkgs = list_packages(args.split)
    with ProcessPoolExecutor() as ex:
        results = list(ex.map(_one, [(str(p), args.backend) for p in pkgs]))
    bad = [(n, d) for n, d in results if d]
    for n, d in bad:
        print(f"DIFF {n}: {', '.join(d)}")
    print(f"{len(pkgs) - len(bad)}/{len(pkgs)} packages identical")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
