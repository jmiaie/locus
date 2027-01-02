# Changelog

All notable changes to Locus are documented here.
Format follows [Keep a Changelog](https://keepachangelog.com/en/1.0.0/).

---

## [Unreleased]

## [1.7.1] - 2027-01-02

Patch release. It ships the work that landed on `main` after 1.7.0: public descriptions that match the README, install and upgrade commands, `locus kg-view`, and YAML tag-filter fixes. Code and stores from 1.7.0 keep working. Tag filters that changed are listed under Fixed; run `locus sync <folder>` to store the corrected tags.

### Changed
- Public descriptions now match the README tagline, "Search your documents, and see why." The PyPI summary in `pyproject.toml` and the MCP Registry text in `server.json` no longer use the old "Vectorless RAG with MCP" / "Search your own files" wording. Those live surfaces change only when this release is published.
- MCP setup examples use `uvx locus-rag@latest mcp ...` so a client start asks for the newest release. [Install or upgrade](docs/install.md) documents `uv tool install --upgrade locus-rag`, `pip install -U locus-rag` and `uvx locus-rag@latest`.
- The Hugging Face demo pin in `space/requirements.txt` is `locus-rag==1.7.1`. Uploading that folder to the Space is a separate step.
- `docs/locus-vs-ompa.md` starts the OMPA MCP server with `uvx --from ompa@latest ompa-mcp`.

### Added
- Release checklist: [docs/RELEASING.md](docs/RELEASING.md). `tests/test_release_sync.py` fails if the version or key descriptions drift.
- **`locus kg-view` shows the knowledge graph as a picture.** It writes one HTML page (`.locus/kg-view.html`, or `--out PATH`) and opens it in the browser. You can pick an entity, choose the day, show ended and future facts, search, pan and zoom, by mouse, touch or keyboard, in light or dark. Until now seeing the graph meant exporting it to Gephi or Graphviz. The store is opened read-only, no dependency is added, and `locus forget` and `locus sync` delete the page in the store. Guide: `docs/features.md#see-the-graph`. Choices, and why:
  - *A file, not a server.* Nothing listens on a port, so there is no address to guard from other pages in the browser, nothing to stop afterwards, and the page can be kept. The price is that it shows the graph as it was when the command ran, and it says so.
  - *No graph library.* The drawing code is part of the page (about 1,500 lines). The usual libraries are larger than the whole page, and one loaded from a CDN would break offline use and tell a third party when you look at your graph.
  - *Text from notes is never markup.* It travels as JSON and is shown as text, and a content security policy allows only the page's own script and style, by hash. A note that holds `<script>` shows `<script>`.
  - *The same page file in Locus and OMPA* (`kg_view.html`, `kg_view.py`), so both look and behave alike. It is copied, because neither package should need the other. A change belongs in both.
  - *Ended facts look different from current ones in every view,* and facts that run the same way between two entities share one line and one label, so labels do not print over each other.
  - *No MCP tool.* A picture is for a person; an agent gets the same facts as text from the tools it has.
- **`locus kg-view` opens a large graph as a map.** With more than 150 entities to show, the page used to start with 150 of them, mixed from everywhere, and could draw 600 at most. It now groups the whole graph, draws each group as one circle (the largest first when there are many), and you go in step by step: from galaxies to systems to planets, in a graph that has them. A path at the top, the browser's Back button and `Escape` lead back up, and search goes to an entity's place on the map. A graph that fits one picture looks as before. The decisions, each with its reason:
  - *Groups come from the links, not from names or folders.* Real notes have no common word for what belongs together. The method is Louvain's, run from fine to coarse, and the page keeps the scale that holds longest. Tested on 576 made-up universes of 3 to 60 galaxies, which suit it better than real notes will: 94 in 100 entities were in a circle made up mostly of their own galaxy, 71 in 100 universes opened as exactly their galaxies, 8 opened one level lower or nearly right, and 21 had galaxies clearly mixed or joined. Small universes with few galaxies did worst. The guide says where the map can differ from what you expect.
  - *A relation that gives each entity one place, shared with a moderate number of others, counts twice.* Without it, a system with one link to its galaxy and one to a system elsewhere is a coin toss, and 19 in 100 universes opened as their galaxies instead of 71. It does not apply above 100 entities per place: with it, a single tag on every note turned a map of topics into a map of tags.
  - *Two names when two entities hold a group together,* because two galaxies joined under one name would mislead.
  - *The page does the grouping, not the command.* The relations you switch off change the groups, so the page needs the method anyway. It makes every page about 30 KB larger.
  - *The same facts give the same map,* in whatever order they are stored: names set the order of work, and ties go to the first.
  - *Dates do not move the map.* Groups and places come from the facts of all dates, so changing the day changes only sizes and lines. The price is that a group can hold together by facts that have ended.
  - *With many lines, each circle keeps its strongest two or three* until you point at it. All of them at once hid the map.
- **Layers: the map regroups around the kind of connection you choose.** One press makes the map from one set of relations (*People*, *Dependencies*, *Part of* and so on), the stars glide to their new circles, and each keeps the color of the circle it was in, so you see what two layers agree on. Each circle now has a color. You can save your own layers in the page. The decisions, each with its reason:
  - *The page suggests layers from relation names.* A list to fill in first would leave most people without any. Names are all it has to go by, and only English ones are known, so any other relation becomes a layer of its own instead of being guessed at.
  - *A press shows one layer, and the tick boxes under Relations combine them.* A row of switches that add up would need two presses for the common case, comparing two layers.
  - *Colors show the layer you came from,* not the first one or the current one. The question after a switch is what changed. The price is that going back shows the colors of the other layer, and *Color these circles instead* is one press.
  - *Six colors that repeat, and never color alone.* More colors are hard to tell apart, and some pairs of these six already are with color blindness. So every old group is also in the list, by name and share, in the order of the slices in the circle.
  - *Each speck is an entity,* or one of a sample that is nearly the same in every layer. It used to stand for a smaller group or an entity, and a group has no single color and cannot fly.
  - *The flight is drawn on a canvas and shows a sample of about 5,000 entities.* It lasts about a second, any press ends it, and it is left out for people who ask their device for less motion.
  - *Your layers are kept in the browser,* because a page cannot write to your store, and an option would have to be typed every time. Only the names of the graph, the layer and its relations are kept: no facts, so nothing that `forget` has to reach.
  - *Back in the browser returns to the layer before,* since a press on a layer changes what you look at as much as going into a group does.
- **`locus kg-view` adjusts itself to three kinds of graph that it drew badly.** A test with 120 notes found a button that did nothing, a layer that was one big knot, and a group too crowded to read. No option was added, because nobody should have to know which one they need. The decisions, each with its reason:
  - *Layers of the same relations share one button, with both names:* "Default (Links)". It happens when the relations that start switched off leave only one kind, as in an OMPA vault with links and no tags. Leaving the second one out without a word would make you look for it.
  - *Folders are drawn as circles, not as dots.* A folder is linked to every note in it, so as an entity it was a hub with a ring of notes around it, and the word `in_folder` on every line. This holds only for a layer of nothing but folder relations. With other relations ticked too, folders are one link among many, as before.
  - *Inside a folder, the names stand in rows, without lines.* The one fact each of them had is where you are. The page does not borrow links from another layer, because a layer shows its own relations and no others.
  - *One folder is one circle.* It says what is true, and the colors still show which groups its notes came from. If there are folders inside it, the map starts with those.
  - *An inner folder is known by its path,* `work/active` in `work`, and not by a fact, because a note can have the name of a folder.
  - *Folders follow the day, and groups of links still do not.* A group is a reading of the links, and it helps when it stays put. "In folder a" is a fact that is true or false on a day.
  - *In a crowded picture, names keep their distance,* from about 30 entities on and fully from 90. In the test, in a window 1920 pixels wide, 89 names and 108 words on lines filled a group of 92 entities. None covered another, and the whole was still hard to read. The best connected get their names first, because they tell you where you are, and the words on lines wait until three names in four have room. Zooming in brings all names back.
  - *No name is out of reach.* Point at a dot to read its name in full. The chosen entity always shows its own, even over other dots, and the list beside the picture has every one.
  - *The nearest dot counts when you press,* in every picture. Dots lie closer together than a finger is wide, and the press could go to the neighbour that was drawn later.
  - *Left as it is:* six colors, so eight groups share some. The reasons are under Layers above, and every group is also named in the list.
- **A link in `locus kg-view` opens the source note in Obsidian.** It is there only when the note was found in an Obsidian vault as the page was made, so a folder of plain files has no dead links. Locus knows sources relative to the folder that was indexed, not where that folder is. It tries the folder the store is in, and `--notes PATH` names another. Either is believed only if at least half of the notes, in a sample of about 200, still have the content that was indexed, because another folder can have a `README.md` too, and a link to the wrong note is worse than none. The link can do nothing but open a note: its form is fixed, and the names of the vault and the note are encoded. Notes with a `#` in their path have none, because Obsidian reads that as a heading.

### Fixed
- **YAML block-list tags are indexed and filterable.** The frontmatter reader only kept `key: value` lines, so `tags:` followed by `- name` stored an empty tag string and tag filters returned nothing. Block lists (indented or not), flow lists, quoted items, mixed-case keys, and comma-separated multi-word tags now survive indexing. Tag filters, `locus_retrieve` hit metadata, `explain`, CLI `--tag`, MCP and HTTP all read the same parsed tags. To pick up block-list tags that were stored empty, run `locus sync <folder>` on an existing store. `locus sync <folder>` rebuilds the store from that folder alone: notes indexed from another folder, and notes deleted from the folder, are removed from the store.
- **Trailing comments and unterminated inline lists in frontmatter tags.** A ` # comment` after a block-list item or an inline list (single- or multi-line) is no longer kept in the tag. A list that is never closed keeps the items written so far. `tags: "bar baz"` (a quoted scalar) is one tag, `bar baz`, so `--tag "bar baz"` finds it and `--tag bar` does not; before, the quotes were dropped and the value was split into `bar` and `baz`. In an inline list, an item written as a hash tag, such as `[#foo, #bar]`, is kept as a tag (`foo`, `bar`) instead of being read as a comment; `# note` with a space after the `#` is still a comment. Stores built by older versions are read with the same rules, so a stored `[ops, Runbook] # main`, `"bar baz"` or `[ops,` still matches its tags. `explain` and hit metadata show a quoted list item that contains a comma, such as `"a, b"`, as one tag. To store the corrected tags, run `locus sync <folder>`. `locus sync <folder>` rebuilds the store from that folder alone: notes indexed from another folder, and notes deleted from the folder, are removed from the store. `locus index <folder>` skips unchanged files and `locus reindex` rebuilds from stored chunks, so neither re-reads the notes.
- **More tag formats read the way 1.7.0 matched them.** An apostrophe inside a word is part of the tag, so `tags: [ops, don't, urgent, won't]` matches `--tag "don't"` again. A quoted value that is a run of hash tags, `tags: "#foo #bar"`, is the tags `foo` and `bar`. A comment on its own line inside a multi-line inline list is dropped, while `#foo` at the start of a line is still a tag. A comment right after the closing bracket, `tags: [foo, bar]#note`, is dropped, as YAML does. Quoted items of a list are stored with their quotes, so a stored `"#foo bar"`, `"[draft]"` or `"[a, b]"` is read as the one tag it is, and a quoted `"#foo bar"` also matches `--tag foo` and `--tag bar`, as in 1.7.0. An unquoted list item with spaces, `[bar baz]`, is one tag and also matches its words, as in 1.7.0. A quoted list item that holds a `#`, such as `"a # b"`, also matches its words, and a tag ending in `#`, such as `C#`, also matches without it (`--tag c`), both as in 1.7.0. A comment after a quoted scalar, `tags: "ops bar" # comment line`, is dropped. A filter value quoted around a word with an apostrophe, `--tag "'don't'"`, finds `don't`. Frontmatter keys are matched without regard to case by `--meta`, so `--meta status=Closed` also finds `Status: Closed`.
- **More tag matches from 1.7.0 restored.** In an inline list, a quote at the start of an item opens a quoted item only when it closes properly, so `tags: ['90s, ops]`, `[ops, '90s]`, `[rock, 'n roll, ops]` and `['tis, ops]` are read as lists again and `--tag ops` finds them; the same holds for a stray double quote (`["90s, ops]`) and for a list followed by a comment. A quoted value with a hash tag before a later comma, such as `tags: "foo, #bar, baz"` or the list item `["foo, #bar, baz", x]`, matches `--tag bar` again. `tags: [[foo]]` matches `--tag foo` again in a store built or synced by this version, as do `[[[foo]]]` and `[[#foo]]`. An unquoted tag that starts or ends with an apostrophe or quote, such as `'90s` in `['90s, ops]` or `rock'`, also matches without it (`--tag 90s`, `--tag rock`), as in 1.7.0. Before a sync, a store built by 1.7.0 keeps such a list as written, and it now also matches the item with its leading apostrophe or quote again, such as `--tag "'tis"` or `--tag "'90s"` on `tags: ['tis, ops]` or `['90s, ops]`. Before a sync, a store built by 1.7.0 still does not match an item that starts with an apostrophe and holds a space, such as `--tag "'n roll"` on `tags: ['n roll, ops]`; a store built or synced by this version matches it.
- **Tag filters that matched on 1.7.0 and no longer match.** Compared with 1.7.0:
  - `--tag bar` or `--tag baz` on a quoted `tags: "bar baz"`. The same holds for a quoted list item `"bar baz"` in a store built or synced by this version; a store built by 1.7.0 still matches it until it is synced, because that store keeps the text as written.
  - `--tag "foo bar"` and `--tag "#foo #bar"`, and the same with `--any-tag`, on any note where the words are separate tags, such as `tags: [foo, bar]`, `tags: "#foo #bar"` or an unquoted `tags: foo bar`. A filter value with spaces now means one tag, so anyone who used `--tag "foo bar"` to ask for two tags gets no results and no warning. To ask for both tags, use `--tag "foo, bar"` or repeat the flag (`--tag foo --tag bar`); to ask for either tag, use `--any-tag "foo, bar"` or `--any-tag foo --any-tag bar`.
  - A word of a quoted scalar that is not a run of hash tags and holds no `#`, such as `--tag ops` on `tags: "ops foo"`.
  - `--tag main` or `--tag note` when that word was only in a comment after a list, and a word that was only in a comment after a quoted scalar, such as `--tag note` on `tags: "ops" # note`.
  - `--tag "C#"` on a plain `c` tag. The other way round still works: `--tag c` finds `C#`, as in 1.7.0.
  - A filter value written with brackets, such as `--tag "[foo]"` or `--tag "foo]"`, on `tags: [foo, bar]`. 1.7.0 dropped the brackets from the filter; now a bracketed filter value is the literal tag, so `--tag "[draft]"` finds a quoted `"[draft]"` item.
  - A filter value with an unmatched quote, such as `--tag '"ops'`, on `tags: ops`. 1.7.0 dropped the quote; now it is part of the value.
  - A tag written in proper quotes that itself starts or ends with an apostrophe or quote no longer matches without it: `--tag tis` on `tags: ["'tis", ops]` or `tags: "'tis"`, and `--tag rock` on `tags: ["rock'", ops]`. The exact text, `--tag "'tis"` or `--tag "rock'"`, finds it. In the same way, the quotes around a value are not part of the tag, so `--tag "'90s"` no longer matches `tags: '90s'` or `tags: ['90s', ops]`; `--tag 90s` does. Before a sync, a store built by 1.7.0 still matches the quoted list items `"'tis"` and `"rock'"` without the apostrophe.
  - An inline list that is never closed and holds a nested list whose item starts with an apostrophe, `tags: [['90s'`, no longer matches `--tag 90s` or `--tag "'90s"`. The list is stored as the one item `['90s'`. This is malformed YAML.
  - Before a sync, a store built by 1.7.0 with an item that starts with an apostrophe and holds a space, such as `tags: ['n roll, ops]`, does not match `--tag "'n roll"`. A store built or synced by this version matches it. This is malformed YAML.

  Words inside a quoted value still match when it is a run of hash tags (`"#foo #bar"`), starts with a hash tag (`"#foo bar"`), or, for a quoted list item or a quoted scalar, holds a `#` and a space (`"a # b"`, `--tag a`). A comma in a filter still means "all of these tags", and a tag that contains a comma, such as a quoted `"a, b"`, still matches by its parts, so `--tag a` finds `["a, b", c]`. A quoted filter value is read without its quotes, so `--tag "'don't'"` finds `don't`. A quoted value that holds a `#` is matched by the words as written, so a word written with brackets, such as `--tag "[foo]"`, finds `'[foo] ## # #baz baz #Bar'`; 1.7.0 dropped the brackets from the filter, so it did not. Before a sync, a store built by 1.7.0 still lacks what 1.7.0 never stored: block lists, mixed-case `Tags:` keys, and everything after the first line of a multi-line inline list. An unsynced 1.7.0 store can also differ from a store built by this version in these cases: a quoted list item `"bar baz"` still matches `--tag bar` until the sync, as said above; a nested inline list, such as `tags: [[foo, bar], foo]`, is kept as written, so a filter value with brackets, such as `--tag "bar]"`, can still match it, while a store built by this version reads the inner list as a stored item `[foo, bar]`, which is matched by its parts `foo` and `bar`; an inline list that is never closed, such as `tags: [#foo,foo bar #note`, keeps a trailing `#note` as written, so `--tag note` can still match it; and an unquoted list item with spaces, such as `#baz Bar` in `tags: [#baz Bar, Bar, ops]`, is matched by its words, but an unsynced store does not match the whole item (`--tag "baz Bar"`) or the item with its `#` (`--tag "#baz Bar"`), which the new store does; the same holds for an item with spaces in an inline list that is never closed (`--tag "foo bar"`).

---

## [1.7.0] - 2026-12-21

Minor release. Every search hit cites its source lines and the SHA-256 of the file as indexed, and `--read-only` starts a server that cannot change its store. Code and stores from 1.6.0 keep working. Why 1.7.0: it adds output fields and an option, and removes nothing.

### Upgrade notes

- **Run `locus index <folder>` once to get line numbers on an existing store.** Hashes appear at once, because the store already had them. Line numbers are worked out while a file is chunked, so they are `null` until then. That run fills them in for unchanged files without rebuilding anything: ids, search postings and extracted facts stay as they are, and `chunks` still counts 0 for them. Until it has run, a store from 1.6 also opens fine with `--read-only`.
- **The `sections` table gains two columns** (`line_start`, `line_end`), added when the store is first opened writable. Locus 1.6.0 can still read and index such a store.

### Added
- **Every search hit has a `citation`: source path, line range and SHA-256 of the file.** `locus_retrieve`, `locus_retrieve_read`, `locus_multi_retrieve`, `locus_cluster_retrieve`, `locus_explain` and `locus retrieve --raw` return `{"path", "line_start", "line_end", "content_sha256", "indexed_at", "basis"}` with each result, and in Python it is `ScoredChunk.citation`. With `parent`, each entry of `spans` also has its own `line_start` and `line_end`. Why: a workflow log that keeps only a path cannot prove later which text an agent was given, because the note may have been edited since. The names are the ones OMPA's citations use, so one reader handles both. All existing fields are unchanged.
  - **The hash describes the indexed version, not the file as it is now,** and `basis: "indexed"` says so in the output. Locus returns text from its index, so that is the version the reader was shown; hashing the file at query time would pair old text with a new hash. To learn whether a file changed since, compare with `sha256sum <file>`. (OMPA does the opposite on purpose: it reads the note at query time and flags `stale`.)
  - **`null` means not known, never a guess:** lines for HTML and RST (converted to text first) and for files that use a bare carriage return as line break; the hash between a change of index options and the next `index`; and both when a document was replaced while the query ran.
  - The cost is two small lookups per hit: median search time on 6,000 chunks went from about 0.85 ms to about 1.05 ms with `limit` 5.
- **Read-only mode: `locus mcp --read-only`, `locus serve --read-only` or `LOCUS_MCP_READ_ONLY=1`.** The server lists only the tools whose `readOnlyHint` is true, in whichever profile is active (6 of 8 in `core`, 30 of 48 in `full`), refuses the others if they are called anyway, and turns `track` off whatever the call says. The store is opened with SQLite's `mode=ro`, so a write that slipped past those checks would still fail, and the store can sit on a read-only mount. Any other store a call names, by `store_path` or through a cluster, is opened the same way and never created. `locus_status` reports `read_only`. In Python: `LocusEngine(path, read_only=True)`, whose writing methods raise `ReadOnlyStoreError`. Choices, and why:
  - **The flag and the variable each turn it on, and neither turns the other off,** so a client that adds arguments cannot loosen what the operator set. An unknown value such as `ture` stops the server instead of starting it writable.
  - **A missing store, or one from 1.1 or older that needs an upgrade, is a startup error** with the command that fixes it, because creating or upgrading it would be a write.
  - **Index settings come from the store.** `LOCUS_ANALYZER`, `LOCUS_CHUNKING` and `LOCUS_INDEX_BACKEND` are ignored: applying them rewrites the index.
  - **It sees updates made by another process.** Such a store is always indexed from outside, so each call checks whether the files changed and then drops the in-memory cache. A writable server still serves cached results until it indexes something itself, as before. A cluster's registry is followed the same way, and a node that cannot be opened is named under `unavailable` in the reply instead of being left out in silence.
  - It limits changes, not reading or the network: `locus_retrieve_read` with `llm: true` still calls the model you configured, and `full` still has tools that read a path you give them.
  - OMPA's server takes the same `--read-only`, with `OMPA_MCP_READ_ONLY`.

### Fixed
- **A file's stored hash always belongs to the text that was indexed.** Indexing read the file twice, once to chunk it and once to hash it, so an edit between the two stored the new hash with the old text, and the next `index` then skipped the file as unchanged. It is now read once.

---

## [1.6.0] - 2026-12-14

Minor release. MCP and HTTP servers gain an opt-in dense re-rank (`--rerank dense`), `locus_index` can index inline text for agents without disk access, and search hits carry their frontmatter `date` and `tags`. Stores with fewer than 3 documents get sensible BM25 scores, hybrid results name every signal that ranked them, and heading words are no longer taken as entities. The core still has zero runtime dependencies; stores and the Python API of 1.5.1 keep working.

### Upgrade notes

- **Hybrid results report a composite provenance and the BM25 score.** `provenance` is now, for example, `bm25+recency` instead of the single signal with the largest raw score, and `score` is the BM25 score instead of that signal's raw value. An optional re-rank still replaces the score afterwards: `--rerank dense` reports each document's fused dense+BM25 score (provenance ends in `+dense`), and a cross-encoder reports its own (`+ce`). Code that compared `provenance` to one name should test membership in `provenance.split("+")`. Plain BM25 results are unchanged.
- **Stores with fewer than 3 documents score differently.** Exact matches no longer sit at the 1e-6 IDF floor, and chunk order inside such a store can change slightly because rarer terms now weigh more. Stores with 3 or more documents are unchanged.
- **Entity lists change when a file is reindexed.** Heading-only words and common section-header words drop out unless linked or used in prose.
- **`locus_index` no longer lists `path` as required** in its schema; a call must give `path`, or `content` with `virtual_path`.

### Added
- **`locus_index`: inline `content` + `virtual_path`.** An agent without write access to the server's disk (for example over `locus serve`) can index a note directly: `{"content": "...", "virtual_path": "notes/standup.md"}`. The text is indexed as that `doc_path`, so results cite it and `locus_forget` with the same string removes its chunks, extracted triples and bulletin entries. Indexing it again replaces the document in one step: `index_text` and `forget` share a lock and the extracted triples are swapped in one transaction (concurrent replacements of one path used to fail with `IntegrityError` or mix two versions' triples), and the old text's bulletin entries are dropped; unchanged text is skipped and keeps them. Python: `LocusEngine.index_text(content, virtual_path)`. Why strict validation: the key comes from a remote caller, so `virtual_path` must be relative with `/` separators, with no `..`, `.` or empty segment, no leading `/` or `~`, no `:` (drive letters, URL schemes), no backslash or control characters, at most 512 characters; content is capped at 5 MB (`locus serve` caps a request body at 1 MB). `path` is no longer schema-required; giving neither form, or both, returns an error with `isError`. A folder indexed with the same relative path shares the key, which we chose over a separate namespace so that the path an agent sends is the path it gets back.
- **`locus_retrieve` hits carry `date` and `tags`** from the document's frontmatter when it has them (tags as a list, in written order), so an agent no longer needs `locus_explain` per hit to see them. Existing fields are unchanged; documents without those keys get no new keys.
- **MCP and HTTP servers: opt-in dense re-rank.** `locus mcp --rerank dense`, `locus serve --rerank dense` or `LOCUS_MCP_RERANK=dense` (the flag wins; `off` is the default) re-rank every search with `all-MiniLM-L6-v2` embeddings fused with BM25: `LiteDenseReranker` (fastembed, `locus-rag[dense-lite]`) when installed, else `DenseReranker` (`locus-rag[dense]`). Until now the dense re-rank was reachable from Python only. It applies to every engine the server opens, cluster nodes included, `locus_status` reports the engine's actual reranker under `rerank` (so an engine built by other code is reported as it is), and the tool list does not change. `LocusCluster` takes an optional `reranker_factory` for this. Without either extra the server exits at startup with the install command. Ranking on LongMemEval-S (470 questions, rerun on 2026-12-13 through the server with the option off and on, `benchmarks/published/2026-12-13-rerank-off-on/`; the same numbers as the 2026-12-11 run): MRR@10 0.9107 with it off and 0.9343 with it on, nDCG@10 0.9043 and 0.9305, R_all@5 0.8596 and 0.8872, all three gains significant; R@5 0.9766 and 0.9787, not significant. Why opt-in, as the maintainer chose on 2026-12-12: the extra installs about 188 MB and the model downloads 87 MB on the first search, and the first search on a new corpus embeds every candidate document (about 7 s on 4 CPU threads), while the default install stays BM25-only with no model and no network access. Turning it on checks the package but downloads nothing until the first search. `tests/test_mcp_rerank.py` checks the default, the flag and env var, the missing-extra error, that every search goes through the re-rank, and that startup downloads nothing.

### Fixed
- **Tiny stores no longer bury exact matches.** In a store with fewer than 3 documents the FTS5 IDF `log((N - n + 0.5) / (n + 0.5))` is zero or negative for nearly every term, so it was floored at 1e-6: an exact match in a 1-document, 2-chunk store scored about 4e-6. Such stores now rescore FTS5's match set with the always-positive Lucene IDF `log(1 + (N - n + 0.5) / (n + 0.5))` (`TINY_CORPUS_DOCS = 3`). A repeated query term counts once per occurrence, as in FTS5 and the legacy backend. Stores with 3 or more documents keep FTS5's scores and ranking exactly (`tests/test_tiny_store.py` checks this).
- **Hybrid provenance names every signal and keeps the BM25 score.** `rrf_fuse` kept the chunk with the largest raw score across signals, but signals use different scales (BM25 is unbounded, recency is 0 to 1), so in the case above recency's 1.0 won and the BM25 hit came back as `provenance: "recency"`, score 1.0, next to a 4.3e-6 BM25 chunk. Hybrid results now keep the BM25 score and list every contributing signal in order, for example `bm25+recency` or `bm25+structural+recency` (an optional re-rank still appends `+dense` or `+ce` and replaces the score with its own). `rrf_fuse`'s defaults are unchanged for other callers (cluster, agentic loop). Recency's weight is scaled by `doc_count / 3` below 3 documents, because ranking one or two documents by date says little about relevance.
- **Heading words are no longer automatic entities.** A note headed `# Production` / `## Benchmarks` listed Production and Benchmarks as chunk entities, and sentence-start header words such as "Eviction" did the same. A word that appears only in the chunk's own headings, or one of a short list of common section-header words, now counts only when it is wiki-linked (`[[...]]`) or used in body prose (once mid-sentence, or twice). Only the heading text the chunker put in front of the body is removed, once, so prose that starts with the same word still counts, and plain-text and code files never treat a `#` line as a heading. Stores pick this up when a file is reindexed.
- **`DenseReranker` (and `LiteDenseReranker`): thread-safe embedding cache.** One re-ranker can now serve several requests at once, which `locus serve --rerank dense` does. Its document-embedding cache is a shared least-recently-used list with no lock, so once it held `cache_docs` documents (4,096 by default) one search could evict a document between another search's lookup and its refresh, and that search failed with `KeyError`. Every read and write of the cache now holds a lock of its own, separate from the model-loading lock; encoding stays outside it, so searches still embed in parallel. Found by Copilot's review of the server re-rank change; `tests/test_dense.py::test_concurrent_doc_scores_share_cache_safely` runs 8 threads against a 3-document cache and failed with `KeyError` before the fix.

### Changed
- **MCP tool text.** `locus_index` marks `locus_diff`, `locus_sync`, `locus_ingest_github` and `locus_ingest_ompa` with "(requires --profile full)", since the default core profile does not list them. `locus_retrieve_read` now says it is offline by default; its `openWorldHint` stays `true` after review on 2026-12-13, because the hint describes what the tool may do (`llm: true` calls the network), MCP has no per-argument hint, and `false` would let a client that blocks network tools by this hint allow that call.

---

## [1.5.1] - 2026-12-12

Patch release. It fixes the `structural.py` list-tags `AttributeError`, hardens `locus serve` (`ThreadingHTTPServer` with a 15s socket timeout, a 1 MB body cap, and a limit of 16 requests at once), and restricts MCP and HTTP paths with the `LOCUS_INDEX_ROOTS` and `LOCUS_STORE_ROOTS` allow-lists. The browser demo adds proxy-aware visitor rate limiting and sandbox caps, and does not count Gradio's loopback MCP queue join a second time. GitHub Actions workflows are least-privilege and pin third-party actions to commit SHAs. The Python API and stores of 1.5.0 keep working.

### Upgrade notes

- **The core MCP and HTTP profile ignores `store_path`.** A call that sends one reads the store the server was started with. `--profile full` still accepts `store_path`, only inside `LOCUS_STORE_ROOTS` (default: the working directory and the store's parent).
- **`locus_index` over MCP or HTTP only indexes paths inside `LOCUS_INDEX_ROOTS`** (same default). A symlink that resolves outside those roots is refused. The CLI and in-process calls with no profile are unchanged.
- **`locus serve` closes an idle socket after 15 seconds, refuses a body over 1 MB, and answers 503 when 16 requests are already running.**

### Fixed

- **List-style YAML tags no longer crash `explain`.** `tags: [deploy, release]` is kept as a list when a result is explained, and that path called `.lower()` on the list (`AttributeError` in `structural.py`). Searches such as "what is said about deploys" and "#meeting" on notes written that way complete, and the tag overlap treats a list, an inline `[a, b]`, and a comma-separated string the same way.
- **`locus serve` is no longer one thread with no timeout.** It uses `ThreadingHTTPServer`, closes a socket that sits idle for 15 seconds, refuses a body over 1 MB (or a negative `Content-Length`) before reading it, and answers 503 when more than 16 requests are already running. One idle connection can no longer freeze `/health`.
- **The core MCP and HTTP profile no longer honors a hidden `store_path`.** A call that sends one reads the store the server was started with. The full profile still accepts `store_path`, only inside `LOCUS_STORE_ROOTS` (or the working directory and the store's parent). `locus_index` from either profile only indexes paths inside `LOCUS_INDEX_ROOTS`, with that same default, and a symlink that resolves outside those roots is refused.
- **The browser demo caps visitors behind the Space proxy, and limits how fast one caller can hit it.** The visitor key understands proxy header forms (ports, brackets, IPv4-mapped addresses, and the headers a proxy sets when `X-Forwarded-For` has only private hops). IPv6 addresses share a `/64`. On a Space, a request with no public address is still capped, by session or together with other unidentified callers, instead of the per-visitor limit turning off. New sandboxes are limited to 20 a minute across everyone, agents cannot take the last 10 of the 30 slots, and Gradio handlers, MCP tools, and the upload route are rate-limited per address and per session. Gradio's own loopback `POST /queue/join` for an MCP tool (`x-gradio-user: mcp` from `127.0.0.1` or `::1`) is not counted again; the same header from any other peer still is. The tool call is charged once at `/mcp/` and once in the per-tool limiter.

### Security

- GitHub Actions workflows declare `permissions: contents: read` and pin third-party actions to commit SHAs. The PyPI job keeps `id-token: write`, plus the artifact read or write scope that job needs.

---

## [1.5.0] - 2026-12-12

Minor release. It fixes the gaps the 2026-12-11 end-to-end MCP smoke test found (error replies not marked as errors, title-only chunks outranking the answer, a Porter stemmer crash, forgotten documents left in the bulletin, relative paths, and more), gives `locus_status` a plainer description and every MCP tool a fuller one, and makes the browser demo on Hugging Face an MCP server with a private upload sandbox. The Python API and stores of 1.4.1 keep working. Why 1.5.0 and not 1.4.2: under Semantic Versioning a patch release holds only fixes that change nothing a caller relies on, and this release also adds reply fields (`store_path` in `locus_status`, `did_you_mean`, `removed_bulletin_entries`), accepts relative paths where only absolute ones worked, changes how new indexes chunk a heading with no text of its own, and marks error replies as errors over MCP. Nothing is removed or renamed, so it is not 2.0.0.

### Upgrade notes

- **MCP error replies now set `isError: true`.** In 1.4.x only the profile refusal did, so a client or agent that checks the flag saw most errors (unknown chunk id, missing `query`, bad `mode`, unknown document) as successes. `locus_index` on a path that does not exist is now an error too.
- **An existing store keeps its title-only chunks until a file changes or the folder is indexed again with `sync`.** `reindex` reuses stored chunks and does not re-chunk. Run `locus --store <store> sync <folder>` once to get the new chunking everywhere.

### Fixed
Found by the 2026-12-11 end-to-end MCP smoke test (locus-rag 1.4.0 from PyPI, core profile, driven over stdio by the `mcp` Python SDK the way an agent calls it; 30 Locus calls, then re-run on `main`). The maintainer asked on 2026-12-12 to fix what it found.

- **MCP: every error reply is now marked as an error.** A tool result with an `error` key now sets `isError: true`. Before, only the profile refusal did, so 4 of the 5 error replies in the smoke test (unknown chunk id, missing `query`, bad `mode`, unknown document) looked like successes to a client or agent that checks the flag. Why this way: every handler already reports failure as a top-level `error` key, so one rule in `_tool_response` covers stdio and HTTP alike.
- **MCP: an unexpected failure says what went wrong.** The reply was the bare exception name (`{"error": "ValueError"}` for `mode: "dense"`). It is now the name and the message (`ValueError: mode must be one of ('bm25', 'hybrid'), got 'dense'`).
- **MCP: `locus_index` on a path that does not exist is an error.** It returned `"files": 1` (the store's document count, not files read) with only a hint, so it looked like a success. It now returns `"error": "Path not found: ..."` with zero counts. The Python API and CLI are unchanged.
- **A heading with no text of its own no longer becomes a chunk; it is joined to the next section.** A document title right above its first subheading (`# Heron backup runbook` then `## Schedule`) was indexed as a chunk holding only the title. It could never answer a question, yet it ranked first on its title words, ahead of the section with the answer (smoke test; the demo's incident note `INC-07` did the same). Joining it keeps the title words, IDs included, searchable with the section under it; a heading-only section at the very end of a document is still indexed on its own, and `heading_context` indexing is unchanged. Why joining and not dropping: dropping made `INC-07` unsearchable, because the ID is only in that heading. Measured with `benchmarks/structure_eval.py`: the look-alike-section set went from R@1 0.0 to 1.0 with the default index (the product name is in a heading-only ancestor, which now travels with the section), and no other number in that script changed. The bundled wiki in `benchmarks/run.py` has no heading-only sections, so its numbers cannot move; BEIR documents have no Markdown headings. Chunk ids of the joined sections are unchanged. An existing store keeps its title-only chunks until the file changes or the folder is indexed again with `sync` (`reindex` reuses stored chunks and does not re-chunk).
- **The Porter stemmer no longer crashes on a long run of `y`, and leaves tokens over 64 characters unstemmed.** A token of about 1,000 or more `y` characters raised `RecursionError` and stopped indexing of the folder (found while building the browser demo's upload, listed under Known issues before). `_cons` now walks back over the run of `y` instead of recursing. Tokens longer than 64 characters are now passed through unstemmed, which is what SQLite FTS5's `porter` tokenizer does (`FTS5_PORTER_MAX_TOKEN`); before, the two backends gave different terms for them (checked against SQLite: a 66-character `...ations` token). The demo's refusal path for a file Locus cannot index stays, and its test now forces the failure.
- **`forget` also removes the document from the context bulletin.** Pinned and hot entries (and archived copies) taken from a forgotten document stayed, so the hot-context bulletin could still put its text into a prompt; the smoke test saw 5 entries still tracked after the only document was forgotten. The result has `removed_bulletin_entries` when any were removed.
- **Entities no longer include capitalised function words** such as "The", "This" or "When" at the start of a sentence. They were listed for nearly every chunk and took slots in the 20-entity cap. The stop list is the same as the `+english` analyzer's.
- **`locus_explain` shows an inline frontmatter list as a list.** `tags: [smoke-test, runbook]` was shown as the string `"[smoke-test, runbook]"`, while tag filters already read it as two tags. Display only; stored values and filtering are unchanged.
- **`inspect`, `related_docs` and `forget` accept a path relative to the working folder.** Documents are stored by absolute path, so `locus_inspect` with `runbook.md` answered "Document not found". A relative path is now tried in its absolute form, and when a document is still not found the error lists up to 3 indexed paths with the same file name under `did_you_mean`.
- **`locus_status` names the store it read** (`store_path`, absolute). A call that sends its own `store_path` gets a different, possibly empty store; the reply now shows which one answered.

The two entries below come from the browser demo work on the same day.

- Browser demo: a visitor's own sandbox used in the last 30 seconds is no longer replaced by their next one, and when all five of a visitor's sandboxes are in use a sixth is refused instead of going over the limit. Before, a sandbox still loading its files could be removed from under the call, and busy sandboxes let a visitor exceed 5. Found by Copilot's review of this change on 2026-12-12; `tests/test_space.py` checks both.
- Browser demo: the in-force date must be written YYYY-MM-DD. The page and the MCP search accepted any form Python reads as a date, such as the ISO week date `2025-W23-1` or `20250601`, and Locus compares dates as text, so such a date filtered wrongly without saying so. Found by an automated review of the OMPA demo, which had the same check, on 2026-12-12; `tests/test_space.py` checks both forms are refused.

### Not changed, on purpose
- A question that shares no words with the answer still misses or ranks it lower with the default BM25 (smoke test: "how long does it take to bring the whole system back from a backup" ranks the Schedule section above the Restore section, because both match only "take" and the title's "backup"). The local embedding re-rank (`locus-rag[dense-lite]`) addresses this in the Python API but is not exposed over MCP; whether to expose it is a product decision, not a bug fix.

### Added
- Browser demo: the Hugging Face Space is also an MCP server, at `https://jmiaie-locus-demo.hf.space/gradio_api/mcp/`, with three read-only tools over the sample notes (`search_notes`, `list_notes`, `read_note`). Why: the maintainer asked on 2026-12-12 for a way to let any agent try Locus without installing it. Two ways were weighed: turning on Gradio's built-in MCP server in the existing free Space, or running the full server over HTTP on a host of its own with a sign-in key. The first was chosen because it is free, needs no new host and reuses the read-only sample index, so it is safe to open to anyone. The full server stays the way to use Locus on your own notes. The tools are three small functions rather than the page's buttons, because the buttons return page Markdown; the buttons stay private. Details in `space/DEPLOY.md`; `tests/test_space.py` checks the tools and that the buttons stay private.
- Browser demo: a "Your own files" tab and five MCP tools (`start_sandbox`, `add_document`, `search_sandbox`, `list_sandbox_documents`, `delete_sandbox`) let a visitor or an agent search up to 10 text files of their own (200 KB each, 1 MB in all; Markdown, text, RST, AsciiDoc, HTML). Why: on 2026-12-12 the maintainer asked for a way to try Locus on one's own files without installing it, kept apart from other visitors and deleted afterwards, the way the OMPA demo's sandbox works. Uploads go to a folder per browser session or per agent (named by a random id made on the server), indexed separately from the sample notes, and deleted on request, about 30 minutes after last use, and at every restart. Files still pass through Hugging Face's servers, so the page says plainly not to upload anything confidential. PDF and Word files are not taken, because Locus reads text and the package has no converter. `tests/test_space.py` checks that sandboxes are separate, ids and file types are checked, limits hold and deletion works.
- Browser demo: "Use sample files" on the "Your own files" tab, and `start_sandbox(with_samples=true)` over MCP, put four short invented documents of different kinds (Markdown, plain text, reStructuredText, HTML) about a made-up bike shop into the visitor's own sandbox, with three suggested questions; the files can also be downloaded from the tab. Why: on 2026-12-12 the maintainer asked for a way to try the upload tab without files to hand, separate from the 14 search notes, with a download so a visitor can see what was indexed. They go through the same checks, limits and deletion as an upload. The third question shows the read loop following an ID (`TKT-118`) from one file to another. `tests/test_space.py` checks that each suggested question finds its file first and that another visitor sees none of it.
- Browser demo: one visitor holds at most 5 sandboxes at once (browser and agent together); starting a sixth replaces that visitor's oldest. Why: a review of the OMPA demo found that one caller could take every sandbox slot in seconds and lock everyone else out, and this demo had the same gap; the maintainer asked for a fix on 2026-12-12. A visitor is told apart by a salted hash of the address Hugging Face's proxy saw, which a caller cannot forge with its own header; the address itself is not stored. `LOCUS_DEMO_PER_VISITOR` changes the number (0 turns it off). The same change reads yes/no options strictly over plain HTTP and keeps the cleanup from removing a sandbox while a call runs in it. Details in `space/DEPLOY.md`; `tests/test_space.py` checks the limit, a forged header, the options and the cleanup.
- `glama.json` at the repository root, with maintainer `jmiaie`, so the Glama MCP listing can be claimed.

### Changed
- MCP: `locus_status` describes what it counts ("Status of the store: how many documents and chunks are indexed, ..."). With the old description ("Full status: corpus, KG, ...") and no `store_path` listed, Llama 3.2 3B did not call it for "how many documents" (0 of 6 runs); with the new one it did in 15 of 15. Measured in `benchmarks/published/2026-12-12-after-the-fix/`.
- Docs only: the local models page records why no setting brings back the 1.4.0 tool list ("Why there is no switch for the old tool list" in `docs/local-models.md`): the old list did better only with the folder workaround, and turned on without it the empty-store bug returns.
- MCP tool definitions. Every tool description now says what the call returns, when to use a sibling tool instead, and any side effect the annotations do not already state. Every parameter has a description. Display titles are longer than the tool names and are copied onto each `tools/list` entry as `title`. The 1.4.1 `store_path` rule stays: no tool advertises `".locus"` as a default, the core profile still omits `store_path` from the list, and `locus_restore` keeps its `.locus-restored` destination default. `locus_status` still leads with how many documents and chunks are indexed.

---

## [1.4.1] - 2026-12-12

Patch release. It fixes the `store_path` default in the MCP tool list, which made small local models and clients that fill in schema defaults read an empty store, expands a leading `~` in paths, and adds `locus demo`. The Python API and stores of 1.4.0 keep working. Three upgrade notes, on where Locus looks for a store, are listed first.

### Upgrade notes

- **A leading `~` in a store path now means the home directory, whatever starts Locus.** Before, a `~` that reached Locus unexpanded made a folder literally named `~` in the working directory. That happened with Windows cmd and older PowerShell, and on any system with an MCP client config file or env block such as `"args": ["mcp", "--store", "~/.locus"]` or `LOCUS_STORE=~/.locus`, because a client starts the server without a shell. A store made that way stays where it is and is no longer the one `~/.locus` opens, so the index can seem to be gone after the upgrade. Pass that store's path with `./` in front (for example `--store ./~/.locus`, which Locus does not expand) or its full path, or move the folder.
- **The default tool list no longer shows `store_path`, and an empty `store_path` is read as not set.** With the `core` profile (the default), the 8 listed tools no longer list the optional `store_path` argument. It is still accepted on every tool that had it, and `--profile full` still lists it, now without a default. A call that sends `"store_path": ""` now uses the server's store; before, it used the server's working directory. A client that builds its calls from the listed schema and needs a different store per call should start the server with `--profile full`.
- **An index built over MCP on 1.4.0 may be in another folder.** With `mcpo`, or a model that copied the advertised `".locus"`, `locus_index` calls on 1.4.0 wrote to `.locus` in the server's working directory instead of the `--store` store. From 1.4.1 every call uses `--store`, so if a search now says the store is empty, index again or point `--store` at that folder. Restart clients that read the tool list once at startup (`mcpo` does) to get the new list.

### Added

- `locus demo`: a one-command walkthrough on sample data. It copies 14 sample notes (a made-up company's handbook, runbooks, decision records, an incident report and meeting notes, shipped inside the package) to `./locus-demo`, indexes them into a store inside that folder and runs four worked examples: why a result matched (`retrieve` and `explain`), what was in force on a date (`--in-force`), following an ID from one note to another (`--read`) and narrowing to one kind of document (`--type`). Each example prints the command behind it, and the output ends with what the demo does not show. `--dir PATH` picks the folder and `--reset` restores the sample notes. The demo never reads or writes the default store and refuses a folder it did not create. Guide: `docs/demo.md`. The examples are data in `locus.demo.EXAMPLES`, and `tests/test_demo.py` checks each one's expected result.
- Browser demo: the same four examples run on a public page, the [Locus demo on Hugging Face](https://huggingface.co/spaces/jmiaie/locus-demo), over a read-only index of the sample notes. Its source is in `space/` and is not part of the package; `tests/test_space.py` checks its handlers in a CI job of its own.

### Changed
- Docs only: `docs/PRD.md`, `docs/locus-vs-ompa.md` and one row of `docs/COMPARISON.md` now refer only to Locus and OMPA.
- The MCP Registry description in `server.json` now reads "Search your own files and see why each result matched. Filter by date. No LLM calls by default." The old one said "over markdown", which stopped being true in 1.4.0.
- MCP: the `locus_explain` tool description ends after what the tool returns; its last sentence, a comparison with vector search, is gone.
- Docs only: the README acknowledgements link MemPalace and obsidian-mind, the projects OMPA's design builds on. `docs/locus-vs-ompa.md` uses the `ompa` and `ompa-mcp` command names that OMPA 1.3.0 introduced. `CLAUDE.md` describes the current default (BM25, with the five other signals as an opt-in re-rank).

### Fixed
- Browser demo (`space/app.py`): a quoted passage that is a list in the note is shown as a list. It was run together on one line. `locus.demo.Hit` has a new `lines` field for this; `text` is unchanged.
- MCP: the core tool list no longer lists `store_path`, and no tool advertises `".locus"` as its default any more. Small local models copied that default into their calls, and clients that fill in schema defaults (`mcpo`) always sent it. The server then used `./.locus` in its own working directory, created empty when missing, instead of the store given with `--store`, so a search answered "store is empty". The argument is still accepted on every tool that had it, `--profile full` still lists it (without a default), and an empty `store_path` is now read as not set. `locus_restore` keeps its `.locus-restored` default, which names a destination. Found by the local models test in `benchmarks/published/2026-12-11-local-models/`; with the README's command, Qwen2.5 3B went from 7 of 24 tasks to 19 of 24 (measured on an earlier build of this fix with the same core tool list).
- A leading `~` in the store path and in the path given to `index`, `sync` and `diff` is now expanded to the home directory by Locus itself. Before, a shell that passes `~` through unchanged (Windows cmd, older PowerShell), or an MCP client config, made `locus --store ~/.locus index ~/notes` create a folder literally named `~` in the working directory. A store that was created that way stays where it is: pass its path with `./` in front (for example `--store ./~/.locus`, which is not expanded) or move the folder. `locus index` with a chunking flag (`--heading-context`, `--chunk-words` and the like) also expands it when it reads the store's current settings, and the zero-files hint no longer says an indexed `~` folder does not exist.

### Documentation

- Local models guide, [docs/local-models.md](https://github.com/jmiaie/locus/blob/main/docs/local-models.md): setup for llama.cpp, LM Studio, Jan, Open WebUI (through `mcpo`) and Ollama, with what was run and what is only matched to vendor documentation. Includes a tool-calling test of the 8 core tools with four small local models, and a known issue in 1.4.0: the tool list advertises `".locus"` as the `store_path` default, which small models and `mcpo` send back, so calls can read an empty store unless the server is started from the folder that holds `.locus`. This release fixes it (see Fixed). Scripts and transcripts: `benchmarks/published/2026-12-11-local-models/`.

---

## [1.4.0] - 2026-12-11

Feature release. The Python API of 1.3.1 keeps working, and a corpus of only `.md` files gives the same chunks and results as before. Two defaults changed and are listed first.

### Upgrade notes

- **Core is now the default MCP tool profile; add `--profile full` for everything.** After upgrading, `locus mcp`, `python -m locus.mcp.server` and `locus serve` list 8 retrieval tools instead of every tool: `locus_index`, `locus_retrieve`, `locus_retrieve_read`, `locus_explain`, `locus_status`, `locus_inspect`, `locus_related_docs` and `locus_forget`. To get every tool back, add `--profile full` to the server command (for example `locus mcp --store /path/to/.locus --profile full`) or set `LOCUS_MCP_PROFILE=full`. The same default applies to the Docker image, whose command is `locus serve`, and to installs through the MCP Registry.
- **Indexing covers more than Markdown by default.** `index`, `sync`, `diff` and `watch` without a pattern now also pick up `.txt`, `.rst`, `.adoc`, `.html` / `.htm` and common code and config files, so the next index or sync of a folder that holds such files adds them to the store. That includes config files (`.yaml`, `.yml`, `.toml`, `.json`), so point Locus at a documents folder, not at a folder that holds secrets. Inside virtual-environment, tool-cache and editor folders the new file types are skipped. To keep the Markdown-only default, pass `--pattern '**/*.md'` or set `LOCUS_INDEX_EXTENSIONS=md`. An explicit pattern selects the same files as before, except that a file with a NUL byte in its first 8 KiB is now skipped as binary.

This release also brings the published package in line with the README's tool count: with `--profile full` the server lists 48 tools. 1.3.1 on PyPI lists 47, because `locus_retrieve_read` was added after it.

### Added

- Opt-in dense re-rank without PyTorch. `pip install "locus-rag[dense-lite]"` installs fastembed (ONNX Runtime), and `locus.dense_lite.LiteDenseReranker` is `DenseReranker` with the same `all-MiniLM-L6-v2` model run through it. It is off by default, and the core never imports it. Its cache key names the backend, so cached results from `DenseReranker` are not reused. On LongMemEval-S (470 questions) its top-10 lists matched `DenseReranker()` on 470 of 470; it installs 29 packages and 188 MB, against 67 packages and 5,586 MB for `[dense]` with default PyPI resolution (measured 2026-12-11). model2vec was evaluated too and not shipped; see `benchmarks/published/2026-12-11-dense-lite/`.
- Opt-in contextual BM25. `LocusEngine(contextual=True)` or `locus index --contextual` prepends an extractive context line (document title, heading path, ISO date) to the text that is indexed. Returned chunk text is unchanged. An optional `context_hook` (or `locus index --context-llm`) may append one sentence; it is never called unless you pass it.
- Opt-in heading-tree retrieval. `LocusEngine(toc=True)` or `locus index --toc` stores a table-of-contents index. `retrieve(..., toc=True)` or `locus retrieve --toc` runs BM25 inside the sections whose headings the query distinguishes, and falls back to flat BM25 otherwise. No learned scorer.
- `retrieve_read` and the MCP tool `locus_retrieve_read`: a bounded retrieve-then-read loop over `retrieve`. With no model it follows identifier-like tokens (`AB-41`) and fuses steps with RRF. Pass `llm=` (MCP: `llm: true` with an API key) to refine with a caller-provided model. `max_steps` is clamped to 8.
- `locus --version` and `locus-rag --version` print the installed version (for example `locus 1.4.0`) and exit 0. The flag works with or without `--store` and before any subcommand.
- First-run hints. When `locus index` or `locus sync` matches 0 files in a directory, the JSON on stdout is unchanged and a `hint:` line on stderr says why and which `--pattern` to try (for example `--pattern '**/*.txt'` for a folder of `.txt` files). The MCP tools `locus_index` and `locus_sync` add an optional `hint` key in the same case.
- Empty-store hints. `locus retrieve` on a store with no documents prints `No results. The store is empty; run: locus index <folder>` (with `--raw`, the hint goes to stderr and stdout stays `[]`). On a non-empty store with no match it prints `No results. Try fewer or different words.` The MCP tools `locus_retrieve` and `locus_retrieve_read` add `hint: "store is empty, call locus_index first"` only when the store has 0 documents.
- MCP tool profiles. `locus mcp`, `python -m locus.mcp.server` and `locus serve` accept `--profile {core,full}`, and the env var `LOCUS_MCP_PROFILE` sets the same thing (the flag wins). `core` serves 8 core tools: `locus_index`, `locus_retrieve`, `locus_retrieve_read`, `locus_explain`, `locus_status`, `locus_inspect`, `locus_related_docs`, `locus_forget`. `full` serves every tool. Calling a tool hidden by the active profile returns a tool error (`isError: true`) that names `--profile full`. An unknown profile exits with status 2.
- MCP tool annotations. Every `tools/list` entry, in both profiles and both transports, has an `annotations` object with `title`, `readOnlyHint`, `destructiveHint`, `idempotentHint` and `openWorldHint`. The MCP protocol version is unchanged.
- More file types by default, stdlib only. With no `--pattern` (CLI) or `pattern` (MCP, Python), `index`, `sync`, `diff`, `watch`, `locus_index`, `locus_sync` and `locus_diff` index `.md`, `.markdown`, `.txt`, `.rst`, `.adoc`, `.html`, `.htm` and common code and config files (`.py .js .ts .tsx .jsx .go .rs .java .rb .c .h .cpp .sh .sql .yaml .yml .toml .json`), matched case-insensitively. RST and AsciiDoc section titles and HTML `<title>`/`<h1>`..`<h6>` become headings for section-aware chunking; HTML `<script>`, `<style>`, `<noscript>`, `<template>` and `<svg>` text is dropped and entities are unescaped. Plain text, code and config files are chunked by word windows, so `#` comments and a leading YAML `---` are not read as Markdown headings or frontmatter; code and config files skip prose triple extraction. Binary files (a NUL byte in the first 8 KiB) are skipped and counted in an optional `skipped_binary` key. With no pattern, files of the new types inside virtual-environment, tool-cache and editor folders (`.venv`, `venv`, `site-packages`, `.tox`, `.nox`, `.eggs`, `.mypy_cache`, `.pytest_cache`, `.ruff_cache`, `.idea`, `.vscode`, `.hg`, `.svn`) are skipped; Markdown there is indexed as before, and an explicit pattern is not affected. `LOCUS_INDEX_EXTENSIONS` (for example `md`, or `md,txt`) narrows or widens the default set. PDF and DOCX are not supported.
- Framework adapters as optional extras, in `locus.integrations`: `LocusRetriever` for LangChain (`pip install "locus-rag[langchain]"`, a `langchain_core` `BaseRetriever` returning `Document`s), `LocusRetriever` for LlamaIndex (`pip install "locus-rag[llamaindex]"`, a `BaseRetriever` returning `NodeWithScore`s) and `locus_search_tool` / `locus_explain_tool` for the OpenAI Agents SDK (`pip install "locus-rag[openai-agents]"`). Every hit carries `doc_path`, `chunk_id`, `score`, `provenance`, `entities` and the `explain()` narrative. The adapters take an existing `LocusEngine` or a `store_path` and never index. `dependencies` stays empty and importing `locus` imports no framework; a missing framework raises an `ImportError` naming the extra. Guide: `docs/integrations.md`; examples: `examples/integrations/`.

The contextual, heading-tree and retrieve-then-read features are opt-in and leave defaults unchanged. The in-repo wiki harness matches the pre-change run on every ablation row.

### Changed

- The MCP server starts with the `core` tool profile: 8 retrieval tools instead of every tool. See the upgrade notes above. Python code that calls `locus.mcp.server._call_tool` directly is not gated. `server.json` launches the same command as before (`locus-rag mcp --store .locus`).
- Default indexing file set. `index`, `sync`, `diff` and `watch` without a pattern now include the file types above, not only `**/*.md`. A corpus of only `.md` files gives the same chunks, chunk ids and results as before; files with an upper-case `.MD` extension are now included. To keep the Markdown-only default, pass `--pattern '**/*.md'` or set `LOCUS_INDEX_EXTENSIONS=md`. An explicit pattern selects the same files as before, except that binary files (a NUL byte in the first 8 KiB) are now skipped under a pattern too. `ingest-ompa` and `ingest-github` stay Markdown-only. A `.txt` file indexed through an explicit pattern is now chunked by word windows instead of by `#` lines.
- The zero-files hint from `locus index` / `locus_index` now names the default file types when no pattern was given, and says when matching files were skipped as binary.
- Score display: a positive score that would round to `0.0000` (for example a one-document corpus, where BM25 IDF collapses) now shows two significant digits (`score=0.000001`) in the CLI, `--raw`, MCP results and context packs. Display only: scoring and ranking are unchanged.
- README restructure. The first screen is now the pitch ("Search your documents, and see why"), a Locus-or-OMPA chooser, one benchmark line, a three-line `uvx` install, a demo GIF (`docs/assets/demo.gif`, recorded from the quick start by `docs/assets/make_demo.py`) and a "Works with" row. A new Install section gives the `uvx` form for Claude Desktop, Claude Code, Cursor, VS Code, Codex and Windsurf. The long sections moved to docs pages without losing content: `docs/architecture.md` (architecture, retrieval pipeline), `docs/features.md` (feature reference including the `dense-lite` note, cluster, OMPA bridge, health diagnostics, KG export), `docs/cli.md`, `docs/benchmarks.md` (full results and how to benchmark your own corpus) and `docs/deployment.md`. The README went from 872 lines to about 300. No code behaviour changed.
- `examples/mcp_sales_demo.py` prints a two-line companion list (Locus and OMPA).
- Docs: the Engineering Wiki smoke test no longer reports default R@5 1.000. A 2026-12-01 re-run of `benchmarks/run.py --no-latency` (seed 42, 113 queries, Python 3.12.3; two runs, same quality) scores default BM25 R@5 0.9204, MRR 0.7233. The 2026-10-20 repeat file is unchanged and is an archive of that day. LongMemEval-S R@5 0.977 / MRR@10 0.911 / 2.3 ms is a different benchmark and is unchanged.

---

## [1.3.1] — 2026-11-24

### Changed

- Package metadata: maintainer is now Micap AI

---

## [1.3.0] — 2026-11-24

API-compatible feature release. `explain_many` is new; `explain()` returns what it did in 1.2.0 and
rankings are unchanged.

### Added

- `LocusEngine.explain_many(chunk_ids, query=None)`: explains several chunks against one query and
  returns exactly what `explain()` returns for each, in order. Work that depends only on the query
  (its terms and posting lists, its entities and the documents they link to, its structural hints)
  is done once per batch instead of once per chunk, facts about an entity are fetched once however
  many chunks mention it, and the lookups share one connection per store. On the construction demo
  corpus, explaining the top 5 results of a query drops from 26.9 ms to 1.8 ms (p50) and the top 20
  from 104 ms to 5.4 ms; `explain()` is unchanged in output.
- `explain()` and `explain_many()` no longer read whole posting lists to decide which query terms a
  chunk contains. They ask the index about the chunks being explained (`Corpus.chunks_containing`).
  The old lookup cost time and memory in proportion to the corpus and returned one row per posting;
  with several threads doing it at once the interpreter lock changed hands on every row and
  throughput fell below that of one thread. On an 11,000-chunk corpus, explaining 5 results went
  from 14 ms to 1 ms on one thread and from 7 to 393 batches/s on eight; a service calling it under
  16 concurrent requests went from 4 to 92 requests/s.
- `Corpus.reuse_connection()` / `TemporalKG.reuse_connection()`: serve the calling thread's point
  lookups (`get_chunk`, posting lists, `sources_for_entity`, `query_entity`) from one connection for
  the duration of a block. Thread-local and re-entrant; write paths are unaffected.

---

## [1.2.0] — 2026-11-12

API-compatible feature release. Every new feature is opt-in; default rankings are unchanged from 1.1.0.

### Added — opt-in ranking features (off by default; no change for existing users)
- **`locus.dense.DenseReranker`** (new extra `locus-rag[dense]`): local MiniLM embeddings scored per document as a max over ~200-word windows, then fused with the BM25 document ranking by RRF (k=60). It plugs into the existing `LocusEngine(reranker=...)` hook. A reranker that has a `bind(engine)` method is now bound to its engine so it can read full document text. On LongMemEval-S (n=470): ΔMRR +0.024 (significant); preference questions 0.572 → 0.793.
- **`route="advice"`** on `DenseReranker`: applies the dense fusion only to advice/recommendation-style queries. It was tuned post hoc on LongMemEval and is not a default. ΔMRR +0.013 (significant), 12 questions better and 0 worse.
- **Date-aware ranking**: `retrieve(..., temporal=True, reference_date=...)` and `LocusEngine(temporal=True, temporal_depth=300)`, in `locus/retrieval/temporal.py` (standard library only). Documents whose frontmatter `date` falls in the window a point-in-time phrase refers to ("3 weeks ago", "last Tuesday", ...) are boosted by RRF. Duration ranges are ignored, and there is no recency prior. Alone: ΔMRR +0.001 (not significant). With dense: temporal-reasoning +0.054 (significant). Details: `benchmarks/published/2026-11-12-ranking/`.

---

## [1.1.0] — 2026-10-24

First release since 1.0.0. Everything listed below ships in this version. Upgrading is API-compatible, but two
defaults change results: the SQLite FTS5 backend with Porter stemming + English stop-words, and BM25 as the default
retrieval mode. Existing stores migrate on first open (one-way; see "Stores migrate automatically").

### Added — LLM query-transform benchmark (2026-10-23)
- **Measured `locus.llm` against a real endpoint** (`openai/gpt-4o-mini` via OpenRouter, temperature 0, all BEIR test queries, paired bootstrap B=10,000). NFCorpus nDCG@10: rewrite 0.347 (+0.018), multi-query 0.350 (+0.021), HyDE 0.359 (+0.030), all significant. SciFact: none significant (+0.003 to +0.008). Added latency about 0.8–2 s per query; $0.015–0.076 per 1,000 queries. Artefacts, including the exact LLM outputs, are in `benchmarks/published/2026-10-23-llm/`. The plugin stays opt-in.
- **Packaging metadata:** `Documentation` and `Benchmarks` project URLs, `Operating System :: OS Independent` and `Topic :: Text Processing :: Indexing` classifiers.

### Added — optional cross-encoder reranking
- **`locus[rerank]` extra** (`sentence-transformers`). `locus.rerank.CrossEncoderReranker` reranks the BM25 top-k with a local cross-encoder (default `cross-encoder/ms-marco-MiniLM-L-6-v2`, CPU).
  - Use it as `LocusEngine(reranker=...)` or `locus retrieve --rerank [--rerank-depth N --rerank-model M]`.
  - It is opt-in: NFCorpus improves by +0.018 nDCG@10 (significant), other benchmarks are not significantly changed, and it costs about 400 ms per query on CPU.
  - The core never imports it.

### Added — chunking options, parent-child retrieval, RM3 (all opt-in; see docs/COMPARISON.md)
- **Chunking options.** `LocusEngine(chunking={...})` / `locus index --chunk-words --overlap-words --heading-context --boundaries` / `LOCUS_CHUNKING`. The settings are stored with the index, and changing them re-chunks on the next `index()`. With no options set, chunks are byte-identical to before.
- **Parent sections.** Sections are stored as parents. `retrieve(..., parent="section"|"doc")` returns the enclosing section or document, with cited character `spans`.
- **RM3 expansion.** `retrieve(..., expansion="rm3", rm3={...})` (`--expand rm3`, MCP `expansion`) adds RM3 pseudo-relevance feedback. It is pure standard library and deterministic, and gives the same rankings on the fts5 and legacy backends. `Corpus.score_terms()` is new.
- **Reranker hook.** `LocusEngine(reranker=...)` adds a generic second-stage reranker hook, with a `retrieve(..., rerank=)` toggle.

### Fixed
- **Symlinks.** Directory indexing (and `watch`/`diff`) no longer follows symlinks by default, so files outside the indexed tree are never read. `follow_symlinks="inside"` follows only links that resolve inside the root, and `True` restores the old behaviour. The setting is also available as `--follow-symlinks no|inside|all` and `LOCUS_FOLLOW_SYMLINKS`.

### Added — metadata filters and optional LLM query transformations
- **`retrieve(..., filters=...)`.** Filters by path glob (include/exclude), frontmatter `type`, tags (all/any), `date` range, point-in-time `as_of` (honours `supersedes`) and custom frontmatter fields (`eq ne in nin gt gte lt lte contains exists`). Available in the API, the CLI (`--path --exclude-path --type --tag --any-tag --date-from --date-to --in-force --meta --filters`) and the `locus_retrieve` MCP tool (`filters`). Filtering happens after ranking with a deepening candidate pool, so scores are unchanged and up to `limit` matches are returned whenever they exist. `LocusEngine.filter_matches()` and `Corpus.doc_frontmatter()` / `supersedes_index()` are new helpers.
- **`locus.llm`.** Provider-agnostic `rewrite`, `multi` (RRF) and `hyde` query transformations over any OpenAI-compatible endpoint (`OPENROUTER_API_KEY`, or `OPENAI_API_KEY` + `OPENAI_BASE_URL`). Standard library only, with usage accounting, a token cap and memoisation. Available as `locus retrieve --llm`. It is opt-in and never imported by the core. Benchmarked on 2026-10-23 (see above).

### Added — on-prem packaging and a construction demo
- **Container image.** `Dockerfile` builds a slim image from the local wheel with `pip --no-index`. The base `python:3.12-slim` is pinned by digest. The image runs as non-root uid 10001, works with a read-only rootfs, has a `/health` HEALTHCHECK and stops cleanly on SIGTERM. `deploy/docker-compose.yml` publishes on host loopback only and uses a token secret, `read_only`, `cap_drop: ALL`, `no-new-privileges` and limits.
- **Offline bundle.** `make offline-bundle` produces a wheel, sdist, `install.sh` and SHA256SUMS in a reproducible tarball. It installs with no network. `make image` / `make image-save` never push anywhere.
- **`locus serve` options.** `--token-file` / `LOCUS_HTTP_TOKEN_FILE` (Docker secrets), plus `LOCUS_HTTP_HOST`, `LOCUS_HTTP_PORT`, `LOCUS_HTTP_TOKEN` and `LOCUS_STORE` env defaults. SIGTERM is treated as Ctrl-C.
- **Smoke test.** `scripts/container-smoke-test.sh` makes 24 checks, run with `--network=none`. All 24 passed with podman.
- **Construction demo.** `examples/construction/` is a synthetic project of 24 documents with 21 labelled questions, covering RFI trace, point-in-time spec and permit queries, KG timeline and citations. R@5 is 0.952 (1.000 on point-in-time questions with the as-of view). The README lists its failures, such as *thickened* vs *thickness*.

### Changed — default analyzer: Porter stemming + English stop-words
- **New `porter+english` default analyzer.** Index and query terms are Porter-stemmed with a new pure-stdlib, deterministic stemmer (`locus.memory.stemmer`). A larger English function-word stop list is also applied. It matches SQLite FTS5's `porter` tokenizer on 38,997 of the 38,998 distinct alphabetic words in BEIR SciFact + NFCorpus, so the `fts5` and `legacy` backends still rank identically. No new dependencies.
- **Other analyzers.** `porter` (stemming only) and `plain` (the previous behaviour) are available through `LocusEngine(analyzer=...)`, `Corpus(analyzer=...)`, `LOCUS_ANALYZER`, `locus reindex --analyzer` and `LocusEngine.reindex(analyzer=...)`.
- **Store migration.** The analyzer is stored in the index. Stores without one, i.e. those written before this change, are re-indexed from stored chunk text with the new default the first time they are opened. To keep the old behaviour, open them with `analyzer="plain"`.
- **Why.** Measured on test splits after selecting on dev splits only (SciFact train, NFCorpus dev), with a paired bootstrap over the same queries:
  - nDCG@10 changes vs `plain`: SciFact 0.668 → 0.681 (+0.013, not significant) and NFCorpus 0.306 → 0.329 (+0.022, significant).
  - LongMemEval-S R@5 vs `plain`: 0.964 → 0.977 (+0.013, significant).
  - vs LlamaIndex BM25 (bm25s): NFCorpus +0.006 (significant), SciFact −0.006 (not significant).
- **BM25 parameters.** k1/b were swept on dev (k1 0.6–2.0 × b 0.3–0.9). The best setting gained ≤ 0.002 nDCG@10 for `porter+english`, and the best parameters disagreed between datasets. FTS5's `bm25()` fixes k1=1.2, b=0.75, so these values are unchanged.
- **Latency.** Query latency is 1.23× `plain` on SciFact and 1.01× on NFCorpus (p50, interleaved in one process). Index build time is about +6–12%.
- **API behaviour.** `top_terms()` / `inspect_doc()` now report index terms (stems), and `get_posting_list()` / `term_chunk_frequency()` map a plain word to its index term.

### Changed — retrieval engine (FTS5 + honest benchmarks)
- **SQLite FTS5 index is the default backend.** BM25 (k1=1.2, b=0.75) is scored inside SQLite with `bm25()`; no new dependencies. If the interpreter's SQLite lacks FTS5, Locus falls back to the pure-Python `legacy` backend, which uses the same formula and gives identical rankings. Choose explicitly with `LocusEngine(index_backend=...)` or `LOCUS_INDEX_BACKEND=fts5|legacy`.
- **Stores migrate automatically.** A 1.0.0 store is rebuilt into FTS5 on first open (`meta.schema_version = 2`) and the old `term_index` is cleared. New `locus reindex [--backend fts5|legacy]` / `LocusEngine.reindex()` rebuilds or switches backends. Migration is one-way: to go back to 1.0.0, index into a fresh store (1.0.0 sees an empty term index in a migrated store).
- **BM25 is the default retrieval mode.** The KG, link-walk, structural, recency and link-popularity signals are now an optional re-rank of the top `rerank_depth` (default 100) BM25 hits with weight `rerank_alpha` (default 0.1): `retrieve(mode="hybrid")`, `LocusEngine(retrieval_mode="hybrid")`, `LOCUS_RETRIEVAL_MODE=hybrid`, `locus retrieve --mode hybrid`, or `mode` on the `locus_retrieve` MCP tool. `as_of=` implies hybrid. Defaults were chosen on BEIR dev splits; on the test splits hybrid was not significantly better than BM25 (paired bootstrap), so it is opt-in.
- **Reads don't write.** `retrieve()` / `stream_retrieve()` no longer post to the bulletin or update the budget unless `track=True`. The `locus_retrieve` MCP tool keeps `track=True` by default; pass `track=false` for read-only calls.
- **Deterministic results.** Ties are broken by index order, file globs are sorted, KG queries have `ORDER BY`, query-type detection no longer depends on `PYTHONHASHSEED`, and RRF ties break on chunk id. Repeated runs in fresh processes return identical rankings.
- **Incremental indexing is cheaper.** Only changed files are re-extracted into the KG; their old auto-extracted triples are replaced instead of duplicated, and manual facts are kept. `forget()` also removes the document's extracted triples (`removed_triples` in the result). Duplicate chunk ids within a file keep the last occurrence. KG triples from 1.0.0 stores are treated as manual, so re-indexing a changed file may duplicate them once; indexing into a fresh store gives a clean graph.
- **Faster at scale (shared 8-vCPU VM).** 100k synthetic docs: index build 21.7 min → 34 s, store 1,324 → 419 MB, BM25 p50 19.0 s → 93 ms. BEIR SciFact p50 878 ms → 2.7 ms.
- **Ablation configs renamed** to match the new pipeline: `full_6signal` → `hybrid_all`, `full_reranked` → `hybrid_reranked`; the baseline runner reports `locus_bm25` and `locus_hybrid`. `locus.bench.beir` scores both modes.

### Fixed — benchmark claims
- **Removed unreproduced numbers.** The README's Engineering Wiki claim (six-signal R@5 0.947 / MRR 0.633) reproduced at 0.867 / 0.594 on 1.0.0 and has been replaced with BEIR SciFact/NFCorpus nDCG@10 with 95% CIs against `rank_bm25`, scaling to 100k docs, and a 5-run determinism check. Locus BM25 is at parity with `rank_bm25` (SciFact 0.668 vs 0.664, NFCorpus 0.306 vs 0.308; differences not significant) and beats the 1.0.0 default by +0.087 / +0.022.
- **`benchmarks/README.md`** documents datasets, protocol and the exact commands; scripts are in `benchmarks/repro/`, summaries in `benchmarks/published/2026-10-20/`.
- **uvx note.** The 1.0.0 wheel has no `locus-rag` script; from 1.1.0 `uvx locus-rag mcp` (as in `server.json`) works. On 1.0.0 use `uvx --from locus-rag locus mcp`.

### Security
- **HTTP server binds `127.0.0.1` by default** (was `0.0.0.0`). Binding any non-loopback host now requires `--token`; `serve()` / `make_server()` raise `ValueError` otherwise. Token comparison is constant-time. `/tools` now requires the token when one is set.
- **DNS-rebinding guard.** Without a token, the HTTP server only serves requests whose `Host` header is loopback, and any browser `Origin` must be loopback or the `--cors-origin` value (403 otherwise). This stops a page on an attacker hostname that re-resolves to 127.0.0.1 from calling tools such as `locus_index` / `locus_export_kg`.
- **No wildcard CORS.** CORS headers are only sent for an explicit `--cors-origin`; `*` is rejected. `POST /rpc` requires `Content-Type: application/json`.
- **Safe snapshot restore.** Extraction uses `tarfile` `filter="data"` where available; archives with absolute, `..`, symlink, hardlink or device members are rejected. `overwrite=True` only wipes an empty directory or an existing Locus store, never the filesystem root or home directory. The `locus_restore` MCP tool only restores to a relative path inside the server's working directory.

### Fixed
- **MCP stdio server honours `--store`.** Tool calls, resources and prompts use the configured store unless a call passes `store_path`; `locus --store X mcp` now works too. The HTTP server uses the engine passed to `serve()`.
- **JSON-RPC:** `ping` returns an empty result; unknown methods with an `id` get a `-32601 Method not found` error (notifications still get no response). The HTTP transport answers `ping` too.
- **OMPA bridge** read a non-existent `source` column (OMPA uses `source_file`) and silently imported 0 triples. It now maps `source_file` → `source`, checks the schema before indexing, and raises `OMPASchemaError` on a mismatch (the MCP tool returns the message).
- **Docs drift:** README version, test count, tool count (47) and full tool table now match the code; tests keep the tool count, version and `server.json` in sync. Install lines show macOS/Linux and Windows forms.

### Added
- **`server.json`** — MCP registry manifest (PyPI `locus-rag`, stdio, `uvx locus-rag mcp --store PATH`) and an `mcp-name` marker in the README.
- **`locus-rag` console script** (alias of `locus`) so `uvx locus-rag ...` works; the `mcp.servers` entry point now parses `--store`.
- **`locus.bench.beir`** — scores Locus and `rank_bm25` on a local BEIR-format dataset (nDCG@10, Recall@k, MRR). No downloads; the embedding baseline is a `NotImplementedError` stub (ROADMAP N3).
- **`docs/PRD.md`, `docs/ROADMAP.md`** — Locus as the retrieval half of the OMPA + Locus MCP bundle.
- **`LocusEngine.stream_retrieve`** — runs the six existing retrieval signals one at a time and yields new chunks as each signal returns, with `StreamingRetriever` time-budget dropout. Not RRF; order can differ from `retrieve()`.
- **`examples/mcp_sales_demo.py`** — end-to-end MCP sales/consulting demo: sample notes → `locus_index` / `locus_retrieve` / `locus_explain` / KG / doctor via the same tool dispatcher MCP clients use (stdlib + locus only)
- **README Companion stack** — honest roles for Locus (retrieval), OMPA (vault memory), CognitionOS (compliance product)
- **README Benchmark Results** — published Engineering Wiki ablation + baseline numbers (from `benchmarks/README.md`); documents how to re-run; notes that a tiny vector baseline is not yet published


---
## [1.0.0] — 2026-05-08

### Added
- **`DocSimilarity`** — TF-IDF cosine similarity between corpus documents; `similar_to(doc_path, limit)` returns nearest neighbours; `similarity_matrix()` returns all pairwise scores; pure stdlib, built on the existing term index
- **`CorpusDiff`** — compare current corpus state against the filesystem without modifying anything; classifies files as `new`, `changed`, `deleted`, or `unchanged`; `has_changes()` fast boolean check
- **`AnnotationStore`** — SQLite-backed chunk annotations; attach arbitrary labels and notes to any chunk; `annotate()`, `remove()`, `get()`, `chunks_with_label()`, `all_labels()`, `clear_chunk()`, `stats()`
- **`RelevanceFeedback`** — SQLite-backed relevance signals; `mark(chunk_id, query, relevant)` persists per-(chunk, query) signals; `score_adjustment()` returns `+0.25` / `-0.40`; wired into `LocusReranker` as a 4th boost
- **`LocusReranker`** updated: four-boost formula — title + entity density + freshness + **feedback**; `feedback` param on constructor
- **`engine.related_docs(doc_path, limit)`** — surface method for `DocSimilarity.similar_to()`
- **`engine.similarity_matrix()`** — surface method for `DocSimilarity.similarity_matrix()`
- **`engine.diff(path, pattern)`** — surface method for `CorpusDiff.diff()`
- **`engine.annotate()`, `get_annotations()`, `chunks_with_label()`** — annotation surface methods
- **`engine.mark_relevant()`, `engine.mark_irrelevant()`** — feedback surface methods
- `engine.status()` now includes `annotations` and `feedback` stats
- New CLI commands: `related`, `diff`, `annotate`, `annotations`, `mark-relevant`, `mark-irrelevant`
- 7 new MCP tools (47 total): `locus_related_docs`, `locus_diff`, `locus_annotate`, `locus_get_annotations`, `locus_chunks_with_label`, `locus_mark_relevant`, `locus_mark_irrelevant`
- `DocSimilarity`, `CorpusDiff`, `AnnotationStore`, `RelevanceFeedback` exported from top-level `locus` package
- 27 new tests (254 total, all passing)

### Changed
- **`__version__` bumped to `1.0.0`** — first stable release milestone
- `pyproject.toml` version updated to `1.0.0`

---

## [0.9.0] — 2026-05-08

### Added
- **`QueryExpander`** — KG-backed query enrichment; resolves alias tokens in the query to their canonical names and appends first-hop KG neighbours as additional search terms; zero-cost when KG is empty
- **`LocusSnapshot`** — portable save/restore for a full Locus store; `save()` packs the store to a `.tar.gz` archive; `load()` extracts to any target path with optional overwrite; `inspect()` shows the manifest without extracting; path-traversal-safe
- **`engine.expand_query(query, max_expansions)`** — surface method for `QueryExpander`
- **`engine.multi_retrieve(queries, limit, as_of)`** — run N query variants through the full six-signal pipeline and fuse all result lists via RRF; deduplicates by `chunk_id`
- **`engine.timeline(entity, as_of)`** — chronological KG view of any entity; facts sorted by `valid_from`; undated facts last; temporal filter supported
- **`engine.snapshot(output_path)`** — convenience wrapper for `LocusSnapshot.save()`
- New CLI commands: `expand`, `multi-retrieve`, `timeline`, `snapshot`, `restore`, `snapshot-info`
- 6 new MCP tools (40 total): `locus_expand_query`, `locus_multi_retrieve`, `locus_timeline`, `locus_snapshot`, `locus_restore`, `locus_snapshot_info`
- `QueryExpander`, `ExpansionResult`, `LocusSnapshot` exported from top-level `locus` package
- 20 new tests (227 total, all passing)

### Changed
- `__version__` bumped to `0.9.0`
- `pyproject.toml` version updated to `0.9.0`

---

## [0.8.0] — 2026-05-08

### Added
- **`AsyncLocusEngine`** — async façade over `LocusEngine` backed by a `ThreadPoolExecutor`; async context manager (`async with`); `__getattr__` pass-through for all sync methods
- **`LocusHooks`** — lightweight event hook system; `on()` decorator, `register()`, `unregister()`, `fire()`, `list_hooks()`, `clear()`; handlers are error-isolated
- **`LocusReasoner`** — multi-hop KG reasoning; `find_paths(a, b, max_depth, predicate_filter)` via BFS; `reason(question)` extracts entities and surfaces connecting chains
- **`GitHubBridge`** — ingest markdown from any GitHub repository; fetches file tree + raw content via GitHub REST API; supports private repos with token or `GITHUB_TOKEN` env var
- **`Corpus.top_terms(limit)`** — corpus-wide top terms ranked by document frequency
- **`Corpus.inspect_doc_terms(doc_path, limit)`** — per-document top terms by chunk coverage
- **`LocusEngine.reason(question, max_depth)`** — delegate to `LocusReasoner.reason()`
- **`LocusEngine.find_paths(entity_a, entity_b, ...)`** — delegate to `LocusReasoner.find_paths()`
- **`LocusEngine.inspect_doc(doc_path, limit)`** — document stats: chunk count, word count, top terms, entities, wikilinks
- **`LocusEngine.top_terms(limit)`** — corpus-wide term frequency report
- **`LocusEngine.set_hooks(hooks)` / `LocusEngine._fire(event)`** — hook integration; fires `pre/post_index`, `pre/post_retrieve`, `pre/post_forget`, `pre/post_add_fact`
- New CLI commands: `reason`, `find-paths`, `inspect`, `top-terms`, `ingest-github`
- New MCP tools: `locus_reason`, `locus_find_paths`, `locus_inspect`, `locus_top_terms`, `locus_ingest_github` (total: 34)
- All new classes exported from top-level `locus` package: `AsyncLocusEngine`, `LocusHooks`, `LocusReasoner`, `GitHubBridge`
- 21 new tests (207 total, all passing)

### Changed
- `__version__` bumped to `0.8.0`
- `pyproject.toml` version updated to `0.8.0`

---

## [0.6.0] — 2026-05-07

### Added
- **KG graph traversal** — `kg.traverse(start, max_depth, predicate_filter, direction)`: BFS walk returning `{entity: [triples]}` for the full reachable subgraph
- **KG pattern matching** — `kg.match(subject, predicate, obj, as_of)`: wildcard query (`*` matches any value); temporal filter supported
- **`LinkPopularityRetriever`** — 6th retrieval signal; ranks documents by inbound wikilink count; lazy-computed and cached until corpus changes; weight 0.2 in RRF
- **`LocusDoctor`** — structured health diagnostics: corpus, KG, bulletin, entity resolver, store size, version; PASS/WARN/FAIL per check
- **`KGExporter`** — export KG to three formats: GraphML (Gephi/Cytoscape/yEd), JSONL (scripting), DOT (Graphviz); auto-detects format from file extension
- New CLI commands: `doctor`, `export-kg`, `kg-traverse`, `kg-match`
- New MCP tools: `locus_doctor`, `locus_export_kg`, `locus_kg_traverse`, `locus_kg_match` (total: 26)
- `LocusDoctor` and `KGExporter` exported from top-level `locus` package

### Changed
- Six-signal retrieval pipeline in `LocusEngine.retrieve()` (was five signals)
- `__version__` bumped to `0.6.0`

---

## [0.5.0] — 2026-05-07

### Added
- **`LocusWatcher`** — poll-based file watcher; detects adds, updates, and deletions via checksum dedup; runs blocking or as a daemon thread; optional `on_change` callback
- **HTTP JSON-RPC transport** — `locus/mcp/http_server.py`; `POST /rpc`, `GET /health`, `GET /tools`; optional Bearer-token auth; CORS headers; zero external deps
- **OMPA Bridge** — `locus/bridge/ompa.py`: indexes markdown + copies KG triples directly from `.palace/knowledge_graph.sqlite3` (identical schema, zero transformation); safe to re-run
- **Evaluation framework** — `LocusEval.score()`: Recall@K + MRR; `EvalReport.summary()` with miss analysis; `score_from_file()` loads QA JSON
- New CLI commands: `watch`, `serve`, `ingest-ompa`, `benchmark`
- New MCP tools: `locus_ingest_ompa`, `locus_benchmark`
- `LocusWatcher`, `LocusEval`, `OMPABridge` exported from top-level package

### Changed
- `__version__` bumped to `0.5.0`

---

## [0.4.0] — 2026-05-07

### Added
- **`locus_explain`** — explains *why* a chunk was retrieved: BM25 matched terms, KG entity links, structural signals, plain-English narrative; unique to graph-based RAG
- **MCP Resources** — all indexed documents exposed as `locus://doc/{path}` via `resources/list` and `resources/read`
- **MCP Prompts** — four live-context templates: `locus_research`, `locus_entity_summary`, `locus_timeline`, `locus_contradiction_analysis`
- **`LocusCluster`** — multi-node cluster; persistent JSON registry; cross-node RRF with node-prefixed provenance (`node_name:signal`)
- New MCP tools: `locus_cluster_retrieve`, `locus_add_node`, `locus_remove_node`, `locus_list_nodes`
- `LocusCluster` exported from top-level package
- `initialize` response now announces `tools`, `resources`, and `prompts` capabilities

### Changed
- `__version__` bumped to `0.4.0`

---

## [0.3.0] — 2026-05-06

### Added — Phase 2 (Retrieval Signal Expansion)
- **`StructuralRetriever`** — scores documents by frontmatter `date`, `tags`, `type`; activates only when structural signals are detected in the query (no noise otherwise)
- **`RecencyRetriever`** — exponential freshness prior; half-life 30 days; weight 0.3 in RRF
- **Section-aware chunking** — `Chunker(section_aware=True)` (default): splits at `#`/`##`/`###` heading boundaries; long sections fall back to word-count; `metadata.section` preserved
- Five-signal RRF pipeline: `[BM25, KG, LinkWalk, Structural, Recency]`

### Added — Phase 3 (KG Intelligence)
- **Prose triple extractor** — 14 relation patterns (`leads`, `works_at`, `is_a`, `part_of`, `replaced`, `depends_on`, `reports_to`, ...); auto-applied during `index()`; no models required
- **`EntityResolver`** — SQLite alias table; transparent resolution inside `TemporalKG.add_triple()` and `query_entity()`
- **Contradiction detection** — `find_contradictions()`: same-predicate triples with different objects and overlapping validity windows
- **`kg.all_entities()`** — all distinct entities for alias suggestion
- New MCP tools: `locus_contradictions`, `locus_add_alias`, `locus_suggest_aliases` (total: 15)

### Changed
- `LocusEngine` now creates `EntityResolver` at init and passes it to `TemporalKG`
- `status()` and `session_start()` include `resolver` stats
- `__version__` bumped to `0.3.0`

---

## [0.2.0] — 2026-05-06 — Phase 1 Hardening

### Added
- **Bulletin persistence** — `ContextBulletin(db_path=...)`: all mutations write-through to SQLite; hot tier survives restarts; tier0/tier1 reconstructed on load
- **Corpus checksum dedup** — `add_file()` hashes file content; skips unchanged files; `force=True` escape hatch; migration-safe via `ALTER TABLE`
- **Stats cache** — `Corpus.doc_count()` and `avg_doc_length()` cached in-process; invalidated by `add_file()` / `remove_file()`
- **Batch chunk fetch** — `get_chunks_batch()`: single `WHERE id IN (...)` query instead of N individual fetches
- **BM25 IDF cache** — term IDF values cached; invalidated when `doc_count` changes
- **Query intent classifier** — `classify_query()`: `KG_FIRST` / `BM25_FIRST` / `BALANCED`; pattern-matched; used to set per-query RRF weights
- **Weighted RRF** — `rrf_fuse(..., weights=[...])`: per-list multipliers
- **`full_content` flag** on `locus_retrieve` MCP tool
- **`intent` override** on `locus_retrieve` MCP tool
- New file: `locus/retrieval/classifier.py`

### Changed
- `LocusEngine.retrieve()` auto-classifies intent and applies weights
- `__version__` bumped to `0.2.0`

---

## [0.1.0] — 2026-05-06 — Initial Release

### Added
- **BM25+ retriever** — Robertson BM25 with delta floor; pure Python; zero external dependencies
- **`TemporalKG`** — SQLite triple store with `valid_from` / `valid_to` validity windows; populated from wikilinks and tags during indexing
- **`LinkWalker`** — wikilink/citation graph traversal from top BM25 hits; score decay per hop depth
- **RRF Fusion** — `rrf_fuse()`: Reciprocal Rank Fusion across all retrieval signals
- **`ContextBulletin`** — tiered context board (Tier 0 Pinned / Tier 1 Hot / Tier 2 Archive); hit-boost + age-decay scoring
- **`ContextBudget`** — soft token monitoring; WARNING / TREND / CRITICAL alerts
- **`LocusEngine`** orchestrator — `index()`, `retrieve()`, `add_fact()`, `query_entity()`, `session_start()`, `wrap_up()`, `status()`
- **MCP server** — 12 tools via JSON-RPC over stdio; compatible with Claude Desktop, Cursor, Windsurf
- **CLI** — `locus index`, `retrieve`, `status`, `session-start`, `wrap-up`, `add-fact`, `query-entity`, `forget`, `sync`, `mcp`
- **Section-aware chunker** — overlap-aware; frontmatter extraction; wikilink extraction
- **`Corpus`** — SQLite-backed inverted index; `add_file()`, `add_directory()`, `remove_file()`
- 40/40 tests passing
