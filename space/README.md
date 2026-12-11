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

- The index is read-only. Visitors cannot add documents, and searches are not stored.
- The sample notes are invented and were written for this demo (MIT license).
- 14 short notes show how Locus behaves. They say nothing about accuracy on your documents.

Run the same examples in a terminal: `uvx --from git+https://github.com/jmiaie/locus locus demo`.

Source: [`space/` in the Locus repository](https://github.com/jmiaie/locus/tree/main/space).
