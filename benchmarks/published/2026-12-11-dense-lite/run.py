"""LongMemEval-S (470 non-abstention questions) for Locus: BM25 vs dense re-rank with a given encoder.

Same documents and settings as ../2026-11-12-ranking/remeasure.py: one session per document with its
session date in YAML frontmatter, retrieve(limit=100, use_cache=False, mode="bm25"), deduplicated to
the top-10 sessions.  Resumable (skips question ids already in the output).  Needs ijson.

    python run.py <variant> longmemeval_s_cleaned.json rows__<variant>.jsonl [first_n]

variant: baseline (BM25) | lite (locus.dense_lite.LiteDenseReranker, the [dense-lite] extra)
       | st (locus.dense.DenseReranker, the [dense] extra) | fe:<fastembed model> | m2v:<model2vec model>
$EMB_THREADS caps encoder threads.
"""
import sys, json, re, time, tempfile, gc, os, logging
from pathlib import Path
logging.disable(logging.WARNING)
VAR, DATA, OUT = sys.argv[1], sys.argv[2], Path(sys.argv[3]); LIMIT = int(sys.argv[4]) if len(sys.argv) > 4 else None
TH = int(os.environ.get("EMB_THREADS", "0")) or None
from locus.core import LocusEngine
from locus.dense import DenseReranker
def dedup(sids, k=10):
    out = []
    for s in sids:
        if s and s not in out: out.append(s)
        if len(out) == k: break
    return out
def iso(d): return d.split(" (")[0].replace("/", "-")
def make_reranker():
    if VAR == "baseline": return None
    if VAR == "st": return DenseReranker(threads=TH)
    if VAR == "lite":
        from locus.dense_lite import LiteDenseReranker
        return LiteDenseReranker()
    kind, _, name = VAR.partition(":")
    if kind == "fe":
        from fastembed import TextEmbedding
        m = TextEmbedding(name, threads=TH)
        return DenseReranker(encoder=lambda texts: [list(map(float, v)) for v in m.embed(texts, batch_size=64)])
    if kind == "m2v":
        from model2vec import StaticModel
        m = StaticModel.from_pretrained(name)
        return DenseReranker(encoder=lambda texts: [list(map(float, v)) for v in m.encode(texts)])
    raise SystemExit(VAR)
R = make_reranker()
done = set()
if OUT.exists(): done = {json.loads(l)["qid"] for l in open(OUT) if l.strip()}
import ijson
n = 0; i = -1
with open(DATA, "rb") as f:
    for e in ijson.items(f, "item"):
        qid = e["question_id"]
        if qid.endswith("_abs"): continue
        i += 1
        if LIMIT is not None and i >= LIMIT: break
        if qid in done: continue
        with tempfile.TemporaryDirectory() as wd:
            dd = Path(wd) / "docs"; dd.mkdir(); back = {}
            for sid, d, sess in zip(e["haystack_session_ids"], e["haystack_dates"], e["haystack_sessions"]):
                k = re.sub(r"[^\w-]", "_", sid); back[k] = sid
                txt = "\n".join(f"{t['role']}: {t['content']}" for t in sess)
                (dd / f"{k}.md").write_text(f"---\ndate: {iso(d)}\n---\n{txt}")
            eng = LocusEngine(store_path=Path(wd) / ".locus", reranker=R); eng.index(dd)
            kw = {"rerank": True} if R is not None else {}
            t = time.perf_counter(); ch = eng.retrieve(e["question"], limit=100, use_cache=False, mode="bm25", **kw); ms = (time.perf_counter() - t) * 1000
            t = time.perf_counter(); eng.retrieve(e["question"], limit=100, use_cache=False, mode="bm25", **kw); ms2 = (time.perf_counter() - t) * 1000
            ranked = dedup([back.get(Path(c.doc_path).stem) for c in ch])
            try: eng.close()
            except Exception: pass
        row = {"qid": qid, "qtype": e["question_type"], "abstention": False, "ranked": ranked, "answers": e["answer_session_ids"],
               "ms": ms, "ms_warm": ms2, "ingest_s": 0.0, "n_sessions": len(e["haystack_session_ids"])}
        with open(OUT, "a") as o: o.write(json.dumps(row) + "\n")
        n += 1; gc.collect()
        print(VAR, n, qid, round(ms, 1), flush=True)
