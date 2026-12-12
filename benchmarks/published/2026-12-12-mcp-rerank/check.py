"""Do engines the MCP server opens with --rerank dense rank like the published dense-lite run?
Same documents and retrieve() call as benchmarks/published/2026-12-11-dense-lite/run.py, but the engine
comes from locus.mcp.server._get_engine after rerank.set_mode("dense"). Also runs with rerank off.
usage: python check.py longmemeval_s_cleaned.json out.jsonl first_n"""
import sys, json, re, tempfile, logging
from pathlib import Path
logging.disable(logging.WARNING)
import ijson
from locus.mcp import rerank as rr, server
DATA, OUT, N = sys.argv[1], Path(sys.argv[2]), int(sys.argv[3])
def dedup(sids, k=10):
    out = []
    for s in sids:
        if s and s not in out: out.append(s)
        if len(out) == k: break
    return out
def iso(d): return d.split(" (")[0].replace("/", "-")
done = {json.loads(l)["qid"] for l in open(OUT)} if OUT.exists() else set()
i = -1
with open(DATA, "rb") as f:
    for e in ijson.items(f, "item"):
        qid = e["question_id"]
        if qid.endswith("_abs"): continue
        i += 1
        if i >= N: break
        if qid in done: continue
        row = {"qid": qid, "answers": e["answer_session_ids"]}
        with tempfile.TemporaryDirectory() as wd:
            dd = Path(wd) / "docs"; dd.mkdir(); back = {}
            for sid, d, sess in zip(e["haystack_session_ids"], e["haystack_dates"], e["haystack_sessions"]):
                k = re.sub(r"[^\w-]", "_", sid); back[k] = sid
                txt = "\n".join(f"{t['role']}: {t['content']}" for t in sess)
                (dd / f"{k}.md").write_text(f"---\ndate: {iso(d)}\n---\n{txt}")
            for mode in ("off", "dense"):
                rr.set_mode(mode); server._engines.clear()
                eng = server._get_engine(str(Path(wd) / f".locus-{mode}"))
                eng.index(dd)
                ch = eng.retrieve(e["question"], limit=100, use_cache=False, mode="bm25")
                row[mode] = dedup([back.get(Path(c.doc_path).stem) for c in ch])
                try: eng.close()
                except Exception: pass
            server._engines.clear()
        with open(OUT, "a") as o: o.write(json.dumps(row) + "\n")
        print(i, qid, flush=True)
