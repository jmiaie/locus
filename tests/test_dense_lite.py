"""Torch-free dense re-rank (LiteDenseReranker). No test downloads a model unless LOCUS_TEST_MODELS=1."""
import importlib.util
import os
import subprocess
import sys
import types

import pytest

from locus.core import LocusEngine
from locus.dense import DenseReranker
from locus.dense_lite import LiteDenseReranker

from .test_dense import DOCS, _docs, bow


class _FakeTextEmbedding:
    """Stands in for ``fastembed.TextEmbedding``: bag-of-words vectors, no download."""

    loads = 0

    def __init__(self, model_name, cache_dir=None, threads=None):
        type(self).loads += 1
        self.model_name = model_name

    def embed(self, texts, batch_size=64):
        return iter(bow(texts))


@pytest.fixture()
def fake_fastembed(monkeypatch):
    mod = types.ModuleType("fastembed")
    mod.TextEmbedding = _FakeTextEmbedding
    monkeypatch.setitem(sys.modules, "fastembed", mod)
    _FakeTextEmbedding.loads = 0
    return mod


@pytest.fixture()
def store(tmp_path):
    d = tmp_path / "docs"
    d.mkdir()
    for k, v in DOCS.items():
        (d / k).write_text(v + "\n")
    p = tmp_path / ".locus"
    LocusEngine(store_path=p).index(d)
    return p


def test_lite_moves_semantic_match_up(fake_fastembed, store):
    q = "can you suggest a hotel for my miami trip?"
    plain = _docs(LocusEngine(store_path=store).retrieve(q, limit=10, use_cache=False))
    rr = LiteDenseReranker()
    assert _FakeTextEmbedding.loads == 0  # loads on first use
    got = _docs(LocusEngine(store_path=store, reranker=rr).retrieve(q, limit=10, use_cache=False))
    assert set(got) == set(plain)
    assert got.index("b.md") <= plain.index("b.md")
    assert _FakeTextEmbedding.loads == 1


def test_same_ranking_as_dense_with_the_same_vectors(fake_fastembed, store):
    q = "can you suggest a hotel for my miami trip?"
    lite = LocusEngine(store_path=store, reranker=LiteDenseReranker()).retrieve(q, limit=10, use_cache=False)
    dense = LocusEngine(store_path=store, reranker=DenseReranker(encoder=bow)).retrieve(q, limit=10, use_cache=False)
    assert [c.doc_path for c in lite] == [c.doc_path for c in dense]


def test_key_names_the_backend_so_results_never_mix():
    assert LiteDenseReranker().key() != DenseReranker().key()
    assert "fastembed:" in LiteDenseReranker().key()
    assert LiteDenseReranker().key() != LiteDenseReranker(model="BAAI/bge-small-en-v1.5").key()
    assert LiteDenseReranker(route="advice").key() != LiteDenseReranker().key()


def test_missing_extra_gives_install_hint(monkeypatch, store):
    monkeypatch.setitem(sys.modules, "fastembed", None)
    eng = LocusEngine(store_path=store, reranker=LiteDenseReranker())
    with pytest.raises(ImportError, match=r'pip install "locus-rag\[dense-lite\]"'):
        eng.retrieve("suggest a hotel", limit=5, use_cache=False)


def test_core_does_not_import_dense_lite():
    code = ("import sys, locus, locus.core; "
            "print('locus.dense_lite' in sys.modules, 'fastembed' in sys.modules, 'torch' in sys.modules)")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True).stdout.split()
    assert out == ["False", "False", "False"]


@pytest.mark.skipif(os.environ.get("LOCUS_TEST_MODELS") != "1" or importlib.util.find_spec("fastembed") is None,
                    reason="set LOCUS_TEST_MODELS=1 with the dense-lite extra to download a model")
def test_real_model_without_torch(store):  # pragma: no cover - only with the extra and LOCUS_TEST_MODELS=1
    code = (
        "import sys\n"
        "from locus.core import LocusEngine\n"
        "from locus.dense_lite import LiteDenseReranker\n"
        f"eng = LocusEngine(store_path={str(store)!r}, reranker=LiteDenseReranker(threads=1))\n"
        "res = eng.retrieve('can you suggest a hotel for my trip?', limit=5, use_cache=False)\n"
        "assert res and any(c.doc_path.endswith('b.md') for c in res), res\n"
        "assert 'torch' not in sys.modules, 'torch imported'\n"
    )
    subprocess.run([sys.executable, "-c", code], check=True)
