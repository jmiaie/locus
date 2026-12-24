"""Run the paraphrase evaluation set.

Usage (from the repo root)::

    python benchmarks/paraphrase_eval/run.py
    python benchmarks/paraphrase_eval/run.py --backend legacy
    python benchmarks/paraphrase_eval/run.py --baseline benchmarks/paraphrase_eval/main-baseline.json

The case file was written before retrieval was changed. Preserve cases compare
the ranked path list with a baseline JSON produced on unmodified main.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from locus.core import LocusEngine  # noqa: E402
from locus.demo import NOTES_DIR  # noqa: E402

HERE = Path(__file__).resolve().parent
CASES = json.loads((HERE / "cases.json").read_text())


def _write_corpus(kind: str, spec: dict, dest: Path) -> None:
    dest.mkdir(parents=True)
    if kind in ("demo", "demo_plus"):
        shutil.copytree(NOTES_DIR, dest / "notes")
        extra = spec.get("extra") or {}
        for rel, text in extra.items():
            path = dest / "notes" / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        return
    for rel, text in spec["files"].items():
        path = dest / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)


def _index(corpus_name: str, backend: str, work: Path) -> LocusEngine:
    spec = CASES["corpora"][corpus_name]
    folder = work / corpus_name
    _write_corpus(spec["kind"], spec, folder)
    engine = LocusEngine(store_path=work / f"{corpus_name}-{backend}.locus", index_backend=backend)
    engine.index(folder)
    return engine


def _paths(hits) -> list[str]:
    out = []
    for h in hits:
        p = h.doc_path.replace("\\", "/")
        if p.startswith("notes/"):
            p = p[len("notes/"):]
        out.append(p)
    return out


def _matches(path: str, needle: str) -> bool:
    return path == needle or path.endswith("/" + needle) or path.endswith(needle)


def judge(case: dict, paths: list[str], baseline: dict | None) -> dict:
    k = CASES["k"]
    top = paths[:k]
    reasons = []
    status = "hit"
    if case.get("expect_empty"):
        if top:
            status = "false_match"
            reasons.append(f"expected no hits, got {top}")
        else:
            status = "correct_empty"
    else:
        missing = [n for n in case.get("must_include") or [] if not any(_matches(p, n) for p in top)]
        banned = [n for n in case.get("must_exclude") or [] if any(_matches(p, n) for p in top)]
        if missing:
            status = "miss"
            reasons.append(f"missing {missing}")
        if banned:
            status = "false_match" if status == "hit" else status
            if status == "miss":
                reasons.append(f"also false match {banned}")
            else:
                status = "false_match"
                reasons.append(f"forbidden {banned}")
        first = case.get("first")
        if first and (not top or not _matches(top[0], first)):
            status = "false_match" if status == "hit" else status
            reasons.append(f"first hit {top[:1]} != {first}")
        first_any = case.get("first_any")
        if first_any and (not top or not any(_matches(top[0], n) for n in first_any)):
            status = "false_match" if status == "hit" else status
            reasons.append(f"first hit {top[:1]} not in {first_any}")
        if status == "hit" and not (case.get("must_include") or first or first_any):
            status = "ok"
    preserve_ok = None
    if case.get("preserve") and baseline is not None:
        want = baseline.get(case["id"])
        preserve_ok = want == paths
        if not preserve_ok:
            reasons.append(f"ranking changed: {want} -> {paths}")
            if status in ("hit", "ok", "correct_empty"):
                status = "rank_change"
    return {
        "id": case["id"],
        "split": case["split"],
        "query": case["query"],
        "paths": paths,
        "status": status,
        "reasons": reasons,
        "preserve_ok": preserve_ok,
    }


def summarize(rows: list[dict]) -> dict:
    def count(split, statuses):
        return sum(1 for r in rows if r["split"] == split and r["status"] in statuses)

    out = {}
    for split in ("dev", "heldout", "all"):
        subset = rows if split == "all" else [r for r in rows if r["split"] == split]
        out[split] = {
            "n": len(subset),
            "hit": sum(1 for r in subset if r["status"] in ("hit", "ok", "correct_empty")),
            "miss": sum(1 for r in subset if r["status"] == "miss"),
            "false_match": sum(1 for r in subset if r["status"] == "false_match"),
            "rank_change": sum(1 for r in subset if r["status"] == "rank_change"),
            "preserve_fail": sum(1 for r in subset if r.get("preserve_ok") is False),
        }
    return out


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--backend", default="fts5", choices=("fts5", "legacy"))
    parser.add_argument("--baseline", type=Path, default=None)
    parser.add_argument("--write-baseline", type=Path, default=None)
    parser.add_argument("--json-out", type=Path, default=None)
    args = parser.parse_args()

    baseline = json.loads(args.baseline.read_text()) if args.baseline else None
    engines: dict[str, LocusEngine] = {}
    rows = []
    recorded = {}
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        for case in CASES["cases"]:
            name = case["corpus"]
            if name not in engines:
                engines[name] = _index(name, args.backend, work)
            hits = engines[name].retrieve(case["query"], limit=CASES["k"])
            paths = _paths(hits)
            recorded[case["id"]] = paths
            rows.append(judge(case, paths, baseline))

    summary = summarize(rows)
    report = {"backend": args.backend, "summary": summary, "rows": rows}
    text = json.dumps(report, indent=2)
    if args.json_out:
        args.json_out.write_text(text)
    if args.write_baseline:
        args.write_baseline.write_text(json.dumps(recorded, indent=2))
    print(json.dumps(summary, indent=2))
    for row in rows:
        if row["status"] not in ("hit", "ok", "correct_empty") or row.get("preserve_ok") is False:
            print(f"{row['status']:12} {row['id']}: {row['query']!r} -> {row['paths']} {row['reasons']}")


if __name__ == "__main__":
    main()
