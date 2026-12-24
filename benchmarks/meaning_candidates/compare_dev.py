"""Compare meaning-candidate approaches on the development set only."""

from __future__ import annotations

import json
import math
import tempfile
import time
from pathlib import Path

from fastembed import TextEmbedding

from locus.core import LocusEngine

ROOT = Path(__file__).resolve().parent / "dev"
MODELS = (
    "sentence-transformers/all-MiniLM-L6-v2",
    "BAAI/bge-small-en-v1.5",
    "snowflake/snowflake-arctic-embed-xs",
)


def load_questions():
    rows = []
    with (ROOT / "questions.jsonl").open(encoding="utf-8") as fh:
        for line in fh:
            rows.append(json.loads(line))
    return rows


def norm(vec):
    n = math.sqrt(sum(x * x for x in vec)) or 1.0
    return [x / n for x in vec]


def cosine(a, b):
    return float(sum(x * y for x, y in zip(a, b)))


def doc_texts(folder: Path) -> dict[str, str]:
    out = {}
    for path in sorted(folder.rglob("*.md")):
        out[str(path.relative_to(folder))] = path.read_text(encoding="utf-8")
    return out


def main_hits(engine, query):
    return [h.doc_path for h in engine.retrieve(query, limit=5, use_cache=False)]


def evaluate(approach, cutoff, margin, main_paths, dense_ranked):
    """Return the top-5 paths a user would see."""
    gated = [(p, s) for p, s in dense_ranked if s >= cutoff]
    if gated and margin > 0 and len(dense_ranked) > 1:
        if dense_ranked[0][1] - dense_ranked[1][1] < margin:
            gated = []
    dense_paths = [p for p, _ in gated]
    if approach == "empty_only":
        if main_paths:
            return main_paths[:5]
        return dense_paths[:5]
    if approach == "append":
        out = list(main_paths)
        for p in dense_paths:
            if p not in out:
                out.append(p)
        return out[:5]
    if approach == "prefer_dense":
        if not dense_paths:
            return main_paths[:5]
        out = list(dense_paths)
        for p in main_paths:
            if p not in out:
                out.append(p)
        return out[:5]
    raise ValueError(approach)


def score(rows, predictions):
    main_miss_rew = []
    rec = 0
    un_main = un_new = un_n = 0
    ord_main = ord_kept = 0
    for row in rows:
        pred = predictions[row["id"]]
        main = predictions[row["id"] + "::main"]
        rel = set(row["relevant"])
        if row["category"] == "reworded" and not (rel & set(main)):
            main_miss_rew.append(row["id"])
            if rel & set(pred):
                rec += 1
        if row["category"] == "unanswerable":
            un_n += 1
            un_main += int(bool(main))
            un_new += int(bool(pred))
        if row["category"] == "ordinary" and (rel & set(main)):
            ord_main += 1
            ord_kept += int(bool(rel & set(pred)))
    return {
        "reworded_main_misses": len(main_miss_rew),
        "reworded_recovered": rec,
        "recover_rate": (rec / len(main_miss_rew)) if main_miss_rew else None,
        "unanswerable_any_main": un_main / un_n,
        "unanswerable_any_new": un_new / un_n,
        "unanswerable_delta_pp": 100 * ((un_new / un_n) - (un_main / un_n)),
        "ordinary_kept": (ord_kept / ord_main) if ord_main else None,
        "ordinary_loss": (1 - ord_kept / ord_main) if ord_main else None,
    }


def main():
    questions = load_questions()
    collections = sorted({q["collection"] for q in questions})
    engines = {}
    texts = {}
    tmp = tempfile.TemporaryDirectory()
    work = Path(tmp.name)
    for name in collections:
        folder = ROOT / "collections" / name
        texts[name] = doc_texts(folder)
        eng = LocusEngine(store_path=work / f"{name}.locus")
        eng.index(folder)
        engines[name] = eng

    main_pred = {}
    for q in questions:
        main_pred[q["id"]] = main_hits(engines[q["collection"]], q["query"])

    report = []
    for model_name in MODELS:
        model = TextEmbedding(model_name, cache_dir=str(Path.home() / ".cache" / "fastembed"), threads=4)
        doc_vecs = {}
        t0 = time.perf_counter()
        for name, docs in texts.items():
            paths = list(docs)
            vecs = [norm([float(x) for x in v]) for v in model.embed([docs[p] for p in paths])]
            doc_vecs[name] = list(zip(paths, vecs))
        embed_s = time.perf_counter() - t0
        q_vecs = {}
        for q in questions:
            q_vecs[q["id"]] = norm([float(x) for x in next(model.embed([q["query"]]))])
        for approach in ("empty_only", "append", "prefer_dense"):
            for cutoff in (0.35, 0.45, 0.55, 0.65):
                for margin in (0.0, 0.05, 0.10):
                    preds = {}
                    for q in questions:
                        ranked = sorted(
                            ((p, cosine(q_vecs[q["id"]], v)) for p, v in doc_vecs[q["collection"]]),
                            key=lambda kv: (-kv[1], kv[0]),
                        )
                        preds[q["id"] + "::main"] = main_pred[q["id"]]
                        preds[q["id"]] = evaluate(approach, cutoff, margin, main_pred[q["id"]], ranked)
                    stats = score(questions, preds)
                    stats.update({
                        "model": model_name, "approach": approach,
                        "cutoff": cutoff, "margin": margin, "embed_s": round(embed_s, 2),
                    })
                    report.append(stats)
        print(model_name, "embedded in", round(embed_s, 2), "s")

    # Prefer configs that meet the development analogues of criteria 1-3.
    def ok(s):
        return (
            s["recover_rate"] is not None and s["recover_rate"] >= 0.5
            and s["unanswerable_delta_pp"] <= 5
            and (s["ordinary_loss"] or 0) <= 0.01
        )

    viable = [s for s in report if ok(s)]
    viable.sort(key=lambda s: (-(s["recover_rate"] or 0), s["unanswerable_delta_pp"], s["cutoff"]))
    out = Path(__file__).resolve().parent / "dev_compare.json"
    out.write_text(json.dumps({"viable": viable[:12], "all": report}, indent=2))
    print("viable", len(viable), "of", len(report))
    for s in viable[:8]:
        print(s["model"], s["approach"], s["cutoff"], s["margin"],
              "recover", round(s["recover_rate"], 3),
              "un_delta_pp", round(s["unanswerable_delta_pp"], 2),
              "ord_loss", s["ordinary_loss"])
    if not viable:
        # Show the closest configs by recovery, then unanswerable delta.
        close = sorted(report, key=lambda s: (-(s["recover_rate"] or 0), s["unanswerable_delta_pp"]))[:8]
        print("no viable config; closest:")
        for s in close:
            print(s["model"], s["approach"], s["cutoff"], s["margin"],
                  "recover", s["recover_rate"],
                  "un_delta_pp", round(s["unanswerable_delta_pp"], 2),
                  "ord_loss", s["ordinary_loss"],
                  "misses", s["reworded_main_misses"])
    tmp.cleanup()


if __name__ == "__main__":
    main()
