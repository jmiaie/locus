"""Locus dense re-rank latency: model load, first query on a fresh LongMemEval-S haystack (embeds every
candidate session), and warm query (embedding cache hit), over the first N non-abstention questions.
Needs ijson.  usage: python latency.py <bm25|st|lite|m2v:<model>> longmemeval_s_cleaned.json 20"""
import json, sys, time, tempfile, re, statistics, logging
from pathlib import Path
T0 = time.perf_counter()
VAR, DATA, N = sys.argv[1], sys.argv[2], int(sys.argv[3])
logging.disable(logging.WARNING)
from locus.core import LocusEngine
R = None
if VAR == "st":
    from locus.dense import DenseReranker; R = DenseReranker()
elif VAR == "lite":
    from locus.dense_lite import LiteDenseReranker; R = LiteDenseReranker()
elif VAR.startswith("m2v:"):
    from model2vec import StaticModel
    from locus.dense import DenseReranker
    _m = StaticModel.from_pretrained(VAR[4:])
    R = DenseReranker(encoder=lambda t: [list(map(float, v)) for v in _m.encode(t)])
t_load = None
if R is not None:
    t = time.perf_counter(); R.encode(["warm up"]); t_load = time.perf_counter() - t
import ijson
qs = []
with open(DATA, "rb") as f:
    for e in ijson.items(f, "item"):
        if not e["question_id"].endswith("_abs"): qs.append(e)
        if len(qs) >= N: break
first, warm = [], []
for e in qs:
    with tempfile.TemporaryDirectory() as wd:
        dd = Path(wd) / "docs"; dd.mkdir()
        for sid, sess in zip(e["haystack_session_ids"], e["haystack_sessions"]):
            (dd / (re.sub(r"[^\w-]", "_", sid) + ".md")).write_text("\n".join(f"{t['role']}: {t['content']}" for t in sess))
        eng = LocusEngine(store_path=Path(wd) / ".locus", reranker=R); eng.index(dd)
        kw = {"rerank": True} if R is not None else {}
        t = time.perf_counter(); eng.retrieve(e["question"], limit=100, use_cache=False, mode="bm25", **kw); first.append((time.perf_counter() - t) * 1000)
        t = time.perf_counter(); eng.retrieve(e["question"], limit=100, use_cache=False, mode="bm25", **kw); warm.append((time.perf_counter() - t) * 1000)
        if R is not None: R._cache.clear()
p95 = lambda xs: round(sorted(xs)[min(len(xs) - 1, int(0.95 * len(xs)))], 1)
print(json.dumps({"variant": VAR, "n": len(qs), "model_load_s": None if t_load is None else round(t_load, 2), "first_query_ms_p50_p95": [round(statistics.median(first), 1), p95(first)],
    "warm_query_ms_p50_p95": [round(statistics.median(warm), 1), p95(warm)], "torch_imported": "torch" in sys.modules}))
