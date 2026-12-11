"""Optional framework adapters for Locus.

Each adapter lives in its own module and needs its own extra:

==========================================  ==========================================
Module                                      Install
==========================================  ==========================================
``locus.integrations.langchain``            ``pip install "locus-rag[langchain]"``
``locus.integrations.llamaindex``           ``pip install "locus-rag[llamaindex]"``
``locus.integrations.openai_agents``        ``pip install "locus-rag[openai-agents]"``
==========================================  ==========================================

Importing ``locus`` or ``locus.integrations`` never imports a framework.  Only
importing one of the modules above does, and a missing framework raises an
``ImportError`` that names the extra to install.

Every adapter wraps an existing :class:`locus.LocusEngine` (or opens one from a
``store_path``) and never indexes on its own.  Results keep Locus's provenance
(``via=bm25``, ``via=kg``, ...) and, by default, the plain-English explanation
from :meth:`locus.LocusEngine.explain` in their metadata.
"""

__all__ = ["langchain", "llamaindex", "openai_agents"]
