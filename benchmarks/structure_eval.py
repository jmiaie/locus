"""Opt-in structure retrieval on the bundled wiki plus two synthetic sets.

    python benchmarks/structure_eval.py

Prints JSON. Does not change the default index or the default retrieve path.
The wiki block is the same EngineeringWiki the main harness uses (seed 42).
Look-alike sections: the product name is only in an ancestor heading, not in
the chunk body. Multi-hop: the answer document shares an identifier with the
first hit and almost none of the question's words.

No network, no extra dependencies.
"""

from __future__ import annotations

import json
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from locus.bench.wiki import EngineeringWiki
from locus.core import LocusEngine


def _metrics(pairs, retrieve, limit: int = 5) -> dict:
    n = len(pairs)
    hit = {1: 0, 3: 0, 5: 0}
    rr = 0.0
    elapsed = []
    for qa in pairs:
        t0 = time.perf_counter()
        chunks = retrieve(qa.query if hasattr(qa, "query") else qa[0])
        elapsed.append((time.perf_counter() - t0) * 1000)
        expected = qa.expected_doc if hasattr(qa, "expected_doc") else qa[1]
        docs = [c.doc_path for c in chunks]
        for k in (1, 3, 5):
            if expected in docs[:k]:
                hit[k] += 1
        if expected in docs:
            rr += 1.0 / (docs.index(expected) + 1)
    return {
        "n": n,
        "R@1": round(hit[1] / n, 4) if n else None,
        "R@3": round(hit[3] / n, 4) if n else None,
        "R@5": round(hit[5] / n, 4) if n else None,
        "MRR": round(rr / n, 4) if n else None,
        "ms_per_query": round(sum(elapsed) / n, 2) if n else None,
    }


def _wiki(flag: str) -> dict:
    corpus = EngineeringWiki(seed=42)
    try:
        doc_dir = corpus.generate()
        with tempfile.TemporaryDirectory(prefix="locus_wiki_") as store:
            kwargs = {}
            if flag == "contextual":
                kwargs["contextual"] = True
            if flag == "toc":
                kwargs["toc"] = True
            engine = LocusEngine(store_path=store, **kwargs)
            engine.index(doc_dir)
            pairs = corpus.qa_pairs

            def retrieve(q):
                if flag == "read":
                    return engine.retrieve_read(q, limit=5, max_steps=3).chunks
                return engine.retrieve(q, limit=5)

            return _metrics(pairs, retrieve)
    finally:
        corpus.cleanup()


def _lookalike(root: Path):
    distractors = ["Windows", "MacOS", "Android", "iOS", "FreeBSD", "OpenBSD", "NetBSD", "Solaris"]
    targets = ["Linux", "Fuchsia", "ChromeOS", "Illumos", "Redox", "QNX", "AIX", "HP-UX"]
    root.mkdir(parents=True, exist_ok=True)
    pairs = []
    for i, name in enumerate(distractors, start=1):
        (root / f"part-{i:02d}.md").write_text(
            f"# Catalog\n\n## {name}\n\n### Installation\n\n"
            "Run the installer for this platform. The license key is "
            f"KEY-{i:03d}. Contact support to activate the product before first launch.\n",
            encoding="utf-8",
        )
    for j, name in enumerate(targets, start=1):
        fname = f"part-{len(distractors) + j:02d}.md"
        key = f"KEY-{len(distractors) + j:03d}"
        (root / fname).write_text(
            f"# Catalog\n\n## {name}\n\n### Installation\n\n"
            "Run the installer for this platform. The license key is "
            f"{key}. Contact support to activate the product before first launch.\n",
            encoding="utf-8",
        )
        pairs.append((f"{name.lower()} license key", fname))
    return pairs


class _Q:
    def __init__(self, query, expected_doc):
        self.query = query
        self.expected_doc = expected_doc


def _lookalike_scores() -> dict:
    out = {}
    with tempfile.TemporaryDirectory(prefix="locus_look_") as tmp:
        tmp = Path(tmp)
        docs = tmp / "docs"
        pairs = [_Q(*p) for p in _lookalike(docs)]
        configs = {
            "default": {},
            "contextual": {"contextual": True},
            "toc": {"toc": True},
        }
        for name, kwargs in configs.items():
            engine = LocusEngine(store_path=tmp / name, **kwargs)
            engine.index(docs)

            def retrieve(q, engine=engine, name=name):
                if name == "toc":
                    return engine.retrieve(q, limit=5, toc=True)
                return engine.retrieve(q, limit=5)

            out[name] = _metrics(pairs, retrieve)
        # Flat retrieve on a tree-indexed store: must match the default ranking.
        tree = LocusEngine(store_path=tmp / "toc")
        default = LocusEngine(store_path=tmp / "default")
        same = []
        for qa in pairs:
            a = [c.doc_path for c in default.retrieve(qa.query, limit=5)]
            b = [c.doc_path for c in tree.retrieve(qa.query, limit=5, toc=False)]
            same.append(a == b)
        out["toc_index_flat_retrieve_matches_default"] = all(same)
    return out


def _hop() -> dict:
    projects = [
        ("Orion", "AB-41", "Q-41"),
        ("Pegasus", "CD-42", "Q-42"),
        ("Apollo", "EF-43", "Q-43"),
        ("Hermes", "GH-44", "Q-44"),
        ("Daedalus", "IJ-45", "Q-45"),
    ]
    with tempfile.TemporaryDirectory(prefix="locus_hop_") as tmp:
        tmp = Path(tmp)
        docs = tmp / "docs"
        docs.mkdir()
        pairs = []
        for name, code, _repl in projects:
            (docs / f"project-{name.lower()}.md").write_text(
                f"# Project {name}\n\nProject {name} uses protocol {code} for authentication "
                "between its services.\n",
                encoding="utf-8",
            )
            (docs / f"catalogue-{name.lower()}.md").write_text(
                f"# Protocol catalogue\n\nProtocol {code} was retired. The replacement code is "
                f"{_repl}.\n",
                encoding="utf-8",
            )
            pairs.append(_Q(
                f"What authentication protocol does Project {name} use now?",
                f"catalogue-{name.lower()}.md",
            ))
        for i in range(10):
            (docs / f"service-{i:02d}.md").write_text(
                f"# Service {i}\n\nThe authentication protocol for service {i} is a local "
                "password use policy.\n",
                encoding="utf-8",
            )
        engine = LocusEngine(store_path=tmp / "store")
        engine.index(docs)
        return {
            "default": _metrics(pairs, lambda q: engine.retrieve(q, limit=5)),
            "retrieve_read": _metrics(
                pairs, lambda q: engine.retrieve_read(q, limit=5, max_steps=3).chunks,
            ),
        }


def main() -> None:
    report = {
        "wiki_seed_42_limit_5": {flag: _wiki(flag) for flag in ("default", "contextual", "toc", "read")},
        "lookalike_sections": _lookalike_scores(),
        "identifier_hop": _hop(),
    }
    json.dump(report, sys.stdout, indent=2)
    print()


if __name__ == "__main__":
    main()
