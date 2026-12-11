"""Locus as a LlamaIndex retriever.  No API key needed.

    pip install "locus-rag[llamaindex]"
    python examples/integrations/llamaindex_retriever.py

The retriever is a ``llama_index.core`` ``BaseRetriever``, so it works with
``RetrieverQueryEngine.from_args(retriever, llm=...)``.  This script stops
before any LLM call.
"""

from _notes import quickstart_engine

from llama_index.core.schema import MetadataMode

from locus.integrations.llamaindex import LocusRetriever

engine = quickstart_engine()
retriever = LocusRetriever(engine=engine, limit=3)

for hit in retriever.retrieve("how are JWT tokens validated?"):
    meta = hit.node.metadata
    print(f"{meta['doc_path']}  via={meta['provenance']}  score={hit.score:.4f}")
    print(f"  why: {meta['explanation']}")
    print("  what the LLM sees:")
    for line in hit.node.get_content(metadata_mode=MetadataMode.LLM).splitlines():
        print(f"    {line}")
