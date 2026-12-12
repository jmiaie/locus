---
title: Locus demo
emoji: 🔎
colorFrom: blue
colorTo: indigo
sdk: gradio
sdk_version: 6.33.0
python_version: "3.12"
app_file: app.py
pinned: false
license: mit
short_description: Search sample notes and see why each result matched
tags:
  - retrieval
  - rag
  - mcp
  - search
---

# Locus demo

A browser demo of [Locus](https://github.com/jmiaie/locus): explainable search over a folder of documents, with no model, no GPU and no vector database.

The page searches 14 sample notes from a made-up company and shows, for every result, the file, the section and the words that matched. Four worked examples are one click away: why a result matched, what was in force on a date, following an ID from one note to another, and narrowing to one kind of document.

- The sample index is read-only, and searches are not stored.
- The sample notes are invented and were written for this demo (MIT license).
- 14 short notes show how Locus behaves. They say nothing about accuracy on your documents.
- You can also search a few text files of your own (up to 10, 200 KB each). They go to a private temporary folder and are deleted when you press Delete or about 30 minutes after you last use them. This is a public demo on Hugging Face's servers: do not upload anything confidential. One visitor holds at most 5 sandboxes; starting another replaces their oldest.
- No files to hand? "Use sample files" adds four short invented documents (a returns policy, a support FAQ, a setup guide and release notes for a made-up bike shop) to your own sandbox, with three questions to try. You can download them from the same tab.
- Agents can use it too: the Space is an MCP server at `https://jmiaie-locus-demo.hf.space/gradio_api/mcp/` with three read-only tools over the same notes (`search_notes`, `list_notes`, `read_note`) and a private sandbox for documents of the agent's own (`start_sandbox`, which can preload the same sample files, and four tools that take its id). For Claude Code: `claude mcp add --transport http locus-demo https://jmiaie-locus-demo.hf.space/gradio_api/mcp/`.

Run the same examples in a terminal: `uvx locus-rag@latest demo`.

Source: [`space/` in the Locus repository](https://github.com/jmiaie/locus/tree/main/space).
