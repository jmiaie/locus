"""Summarise rows written by run.py: metrics for --rerank off and dense, paired dense minus off,
by question type, latency, and agreement with the published 2026-12-11 rows.
Same metric code and bootstrap as ../2026-12-11-dense-lite/analyze.py (paired, B=10000, seed 20261020).

    python analyze.py rows.jsonl > summary.json      (add --partial to summarise fewer than 470)"""
import json, sys
from collections import defaultdict
from pathlib import Path
import numpy as np

B, SEED = 10000, 20261020
H = Path(__file__).resolve().parent
rows = {}
for f in [a for a in sys.argv[1:] if a != "--partial"]:
    for line in open(f):
        if line.strip():
            r = json.loads(line)
            rows[r["qid"]] = r
rows = [rows[k] for k in sorted(rows)]
if len(rows) != 470 and "--partial" not in sys.argv:
    sys.exit(f"{len(rows)} of 470 questions in the rows; wait for every shard (or pass --partial)")


def hit(rk, a, k=5): return float(bool(set(rk[:k]) & set(a)))
def hit_all(rk, a, k=5): return float(set(a) <= set(rk[:k]))
def rr(rk, a):
    for i, d in enumerate(rk[:10]):
        if d in set(a):
            return 1 / (i + 1)
    return 0.0
def ndcg(rk, a, k=10):
    s = set(a)
    dcg = sum(1 / np.log2(i + 2) for i, d in enumerate(rk[:k]) if d in s)
    idcg = sum(1 / np.log2(i + 2) for i in range(min(k, len(s))))
    return dcg / idcg


METRICS = {"R@5": hit, "R@10": lambda rk, a: hit(rk, a, 10), "R_all@5": hit_all, "MRR@10": rr, "nDCG@10": ndcg}


def boot(x):
    x = np.asarray(x, float)
    m = x[np.random.default_rng(SEED).integers(0, len(x), (B, len(x)))].mean(1)
    return [round(float(np.percentile(m, 2.5)), 4), round(float(np.percentile(m, 97.5)), 4)]


def pct(x, p): return round(float(np.percentile(x, p)), 1)


out = {"n": len(rows), "modes": {}, "dense_minus_off": {}, "by_type": {}, "latency_ms": {}}
for mode in ("off", "dense"):
    out["modes"][mode] = {}
    for name, fn in METRICS.items():
        v = [fn(r[mode], r["answers"]) for r in rows]
        out["modes"][mode][name] = [round(float(np.mean(v)), 4), boot(v)]
for name, fn in METRICS.items():
    d = [fn(r["dense"], r["answers"]) - fn(r["off"], r["answers"]) for r in rows]
    lo, hi = boot(d)
    out["dense_minus_off"][name] = {"diff": round(float(np.mean(d)), 4), "ci": [lo, hi],
                                    "significant": lo > 0 or hi < 0,
                                    "better": int(sum(x > 0 for x in d)), "worse": int(sum(x < 0 for x in d))}
types = defaultdict(list)
for r in rows:
    types[r["qtype"]].append(r)
for t, rs in sorted(types.items()):
    out["by_type"][t] = {"n": len(rs), **{f"MRR@10_{m}": round(float(np.mean([rr(r[m], r["answers"]) for r in rs])), 4)
                                         for m in ("off", "dense")}}
for key in ("off_ms", "off_ms_warm", "dense_ms", "dense_ms_warm"):
    v = [r[key] for r in rows]
    out["latency_ms"][key] = {"p50": pct(v, 50), "p95": pct(v, 95)}
v = [r["index_s"] for r in rows]
out["index_s"] = {"p50": round(float(np.percentile(v, 50)), 2), "p95": round(float(np.percentile(v, 95)), 2)}
pub = H.parent / "2026-12-11-dense-lite"
agree = {}
for mode, f in (("off", "rows__bm25.jsonl"), ("dense", "rows__dense_lite.jsonl")):
    p = {json.loads(l)["qid"]: json.loads(l)["ranked"] for l in open(pub / f)}
    agree[mode] = sum(r[mode] == p.get(r["qid"]) for r in rows)
out["same_top10_as_published_2026_12_11"] = agree
out["lists_differ_off_vs_dense"] = sum(r["off"] != r["dense"] for r in rows)
print(json.dumps(out, indent=1))
