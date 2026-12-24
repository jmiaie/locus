"""Score a sealed question set.

The folder must contain::

    collections/<name>/**/*.md
    questions.jsonl

Each questions.jsonl row has id, collection, category (reworded, ordinary,
unanswerable), query, and relevant (paths relative to the collection; empty
when unanswerable).

The runner scores three systems: main, this branch with meaning off, and
this branch with meaning on. An unanswerable question "returns any result"
when retrieve(..., limit=5) returns a non-empty list, which is what a user
sees.
"""

from __future__ import annotations

import argparse
import json
import math
import random
import sys
import tempfile
from pathlib import Path


def load_questions(folder: Path) -> list[dict]:
    rows = []
    with (folder / "questions.jsonl").open(encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def bootstrap_ci(values: list[float], seed: int = 20261224, draws: int = 2000) -> tuple[float, float, float]:
    if not values:
        return (0.0, 0.0, 0.0)
    rng = random.Random(seed)
    n = len(values)
    means = []
    for _ in range(draws):
        sample = [values[rng.randrange(n)] for _ in range(n)]
        means.append(sum(sample) / n)
    means.sort()
    return (sum(values) / n, means[int(0.025 * draws)], means[int(0.975 * draws)])


def hit(paths: list[str], relevant: list[str]) -> bool:
    rel = set(relevant)
    return any(p in rel or p.endswith("/" + r) or p == r for p in paths for r in rel)


def run_system(pkg: str, folder: Path, questions: list[dict], meaning: bool) -> dict:
    for name in list(sys.modules):
        if name == "locus" or name.startswith("locus."):
            del sys.modules[name]
    sys.path = [pkg] + [p for p in sys.path if p != pkg]
    from locus.core import LocusEngine

    engines = {}
    per = []
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        for q in questions:
            coll = q["collection"]
            if coll not in engines:
                store = work / f"{coll}.locus"
                eng = LocusEngine(store_path=store)
                eng.index(folder / "collections" / coll)
                engines[coll] = eng
            kwargs = {"limit": 5, "use_cache": False}
            if meaning:
                kwargs["meaning"] = True
            hits = engines[coll].retrieve(q["query"], **kwargs)
            paths = [h.doc_path for h in hits]
            per.append({
                "id": q["id"],
                "collection": coll,
                "category": q["category"],
                "query": q["query"],
                "relevant": q["relevant"],
                "paths": paths,
                "any_result": bool(paths),
                "found": hit(paths, q["relevant"]) if q["category"] != "unanswerable" else (not paths),
            })
    return {"per_question": per}


def summarize(main_rows: list[dict], rows: list[dict]) -> dict:
    by_id = {r["id"]: r for r in main_rows}
    cats = {}
    for row in rows:
        cats.setdefault(row["category"], []).append(row)
    out = {"categories": {}}
    reworded_main_miss = [
        r for r in cats.get("reworded", [])
        if not hit(by_id[r["id"]]["paths"], r["relevant"])
    ]
    recovered = [1.0 if hit(r["paths"], r["relevant"]) else 0.0 for r in reworded_main_miss]
    ordinary_main_hit = [
        r for r in cats.get("ordinary", [])
        if hit(by_id[r["id"]]["paths"], r["relevant"])
    ]
    ordinary_kept = [
        1.0 if hit(r["paths"], r["relevant"]) else 0.0 for r in ordinary_main_hit
    ]
    un_main = [1.0 if by_id[r["id"]]["any_result"] else 0.0 for r in cats.get("unanswerable", [])]
    un_new = [1.0 if r["any_result"] else 0.0 for r in cats.get("unanswerable", [])]
    for name, rows_c in cats.items():
        found = [1.0 if r["found"] else 0.0 for r in rows_c]
        mean, lo, hi = bootstrap_ci(found)
        out["categories"][name] = {
            "n": len(rows_c),
            "found": sum(found),
            "rate": mean,
            "ci95": [lo, hi],
            "any_result": sum(1 for r in rows_c if r["any_result"]),
        }
    rec_mean, rec_lo, rec_hi = bootstrap_ci(recovered)
    out["reworded_main_misses"] = len(reworded_main_miss)
    out["reworded_recovered_rate"] = rec_mean
    out["reworded_recovered_ci95"] = [rec_lo, rec_hi]
    out["ordinary_main_hits"] = len(ordinary_main_hit)
    out["ordinary_kept_rate"] = (sum(ordinary_kept) / len(ordinary_kept)) if ordinary_kept else None
    out["unanswerable_any_main"] = (sum(un_main) / len(un_main)) if un_main else None
    out["unanswerable_any_new"] = (sum(un_new) / len(un_new)) if un_new else None
    if un_main:
        out["unanswerable_delta_pp"] = 100 * (out["unanswerable_any_new"] - out["unanswerable_any_main"])
    return out


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("sealed_folder")
    parser.add_argument("--main", required=True, help="Path to a checkout of main")
    parser.add_argument("--branch", required=True, help="Path to this branch")
    parser.add_argument("--out", default="-")
    args = parser.parse_args()
    folder = Path(args.sealed_folder)
    questions = load_questions(folder)
    systems = {
        "main": run_system(args.main, folder, questions, meaning=False),
        "branch_meaning_off": run_system(args.branch, folder, questions, meaning=False),
        "branch_meaning_on": run_system(args.branch, folder, questions, meaning=True),
    }
    main_rows = systems["main"]["per_question"]
    report = {
        "systems": {
            name: {
                "summary": summarize(main_rows, payload["per_question"]),
                "per_question": payload["per_question"],
            }
            for name, payload in systems.items()
        }
    }
    text = json.dumps(report, indent=2)
    if args.out == "-":
        print(text)
    else:
        Path(args.out).write_text(text)


if __name__ == "__main__":
    main()
