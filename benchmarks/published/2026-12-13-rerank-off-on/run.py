"""LongMemEval-S (470 non-abstention questions) through the MCP server's own engines,
with --rerank off and --rerank dense.

Same documents and retrieve() call as ../2026-12-11-dense-lite/run.py (one session per document,
session date in YAML frontmatter, retrieve(limit=100, use_cache=False, mode="bm25"), deduplicated
to the top-10 sessions), but each engine comes from locus.mcp.server._get_engine after
rerank.set_mode(...), the code path that `locus mcp --rerank` uses. Both modes search the same
store, indexed once per question. Resumable; shardable.

    python run.py longmemeval_s_cleaned.json rows.jsonl [shard nshards]
"""
import sys, json, re, time, tempfile, gc, logging
from pathlib import Path
logging.disable(logging.WARNING)
import ijson
from locus.mcp import rerank as rr, server

DATA, OUT = sys.argv[1], Path(sys.argv[2])
SHARD, NSH = (int(sys.argv[3]), int(sys.argv[4])) if len(sys.argv) > 4 else (0, 1)


def dedup(sids, k=10):
    out = []
    for s in sids:
        if s and s not in out:
            out.append(s)
        if len(out) == k:
            break
    return out


def iso(d):
    return d.split(" (")[0].replace("/", "-")


done = {json.loads(l)["qid"] for l in open(OUT)} if OUT.exists() else set()
i = -1
with open(DATA, "rb") as f:
    for e in ijson.items(f, "item"):
        qid = e["question_id"]
        if qid.endswith("_abs"):
            continue
        i += 1
        if i % NSH != SHARD or qid in done:
            continue
        row = {"qid": qid, "qtype": e["question_type"], "answers": e["answer_session_ids"],
               "n_sessions": len(e["haystack_session_ids"])}
        with tempfile.TemporaryDirectory() as wd:
            dd = Path(wd) / "docs"
            dd.mkdir()
            back = {}
            for sid, d, sess in zip(e["haystack_session_ids"], e["haystack_dates"], e["haystack_sessions"]):
                k = re.sub(r"[^\w-]", "_", sid)
                back[k] = sid
                txt = "\n".join(f"{t['role']}: {t['content']}" for t in sess)
                (dd / f"{k}.md").write_text(f"---\ndate: {iso(d)}\n---\n{txt}")
            store = str(Path(wd) / ".locus")
            for n, mode in enumerate(("off", "dense")):
                rr.set_mode(mode)
                server._engines.clear()
                eng = server._get_engine(store)
                if n == 0:
                    t = time.perf_counter(); eng.index(dd); row["index_s"] = time.perf_counter() - t
                t = time.perf_counter()
                ch = eng.retrieve(e["question"], limit=100, use_cache=False, mode="bm25")
                row[f"{mode}_ms"] = (time.perf_counter() - t) * 1000
                t = time.perf_counter()
                eng.retrieve(e["question"], limit=100, use_cache=False, mode="bm25")
                row[f"{mode}_ms_warm"] = (time.perf_counter() - t) * 1000
                row[mode] = dedup([back.get(Path(c.doc_path).stem) for c in ch])
                try:
                    eng.close()
                except Exception:
                    pass
            server._engines.clear()
        with open(OUT, "a") as o:
            o.write(json.dumps(row) + "\n")
        gc.collect()
        print(i, qid, round(row["dense_ms"]), flush=True)
