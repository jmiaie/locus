"""Locus as a LangChain retriever.  No API key needed.

    pip install "locus-rag[langchain]"
    python examples/integrations/langchain_retriever.py

The retriever is a ``langchain_core`` ``BaseRetriever``, so it drops into any
chain that takes one (for example ``create_retrieval_chain``).  This script
stops before any LLM call.
"""

from _notes import quickstart_engine

from locus.integrations.langchain import LocusRetriever

engine = quickstart_engine()
retriever = LocusRetriever(engine=engine, limit=3)

for doc in retriever.invoke("how are JWT tokens validated?"):
    meta = doc.metadata
    print(f"{meta['doc_path']}  via={meta['provenance']}  score={meta['score']:.4f}")
    print(f"  {doc.page_content.splitlines()[-1]}")
    print(f"  why: {meta['explanation']}")
