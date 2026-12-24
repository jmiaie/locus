# Demo: four worked examples

`locus demo` copies a small sample folder next to you, indexes it and runs four questions. Each one shows one thing Locus does and the command behind it, so you can run it again with your own words. Back to the [README](../README.md). The same examples run in a browser at the [Locus demo on Hugging Face](https://huggingface.co/spaces/jmiaie/locus-demo).

Nothing leaves your machine and no model is called. The demo writes only inside the folder it creates (`./locus-demo` unless you pass `--dir`). It never touches your default `.locus` store, and it refuses the current folder as `--dir` for that reason.

The blocks below show the demo's own output. It prints a shorter view than the commands do: the same hits, with the file, the section and the passage. Run a command yourself to see its full output.

## Run it

```bash
locus demo                  # creates ./locus-demo and prints the walkthrough
locus demo --dir ~/try      # use another folder
locus demo --reset          # put the sample notes back as shipped (removes notes you added)
```

The `demo` command arrived in release 1.4.1. With [uv](https://docs.astral.sh/uv/) it runs with nothing installed:

```bash
uvx locus-rag@latest demo
```

`@latest` makes `uvx` fetch the newest release. Plain `uvx locus-rag demo` reuses a copy of Locus that `uvx` downloaded earlier, and a copy older than 1.4.1 does not know the `demo` command.

Running it again reuses the folder and keeps any notes you edited. The demo refuses to write into a folder it did not create.

## The sample folder

14 Markdown notes from Lanternfish, a made-up nine-person company that runs a bike rental booking app: a handbook, four runbooks, two decision records, one incident report and two meeting notes. Every person, date and number in them is invented. The text was written for this demo and is under the repository's MIT license ([about the notes](../locus/demo/ABOUT.md), [the notes](../locus/demo/notes)).

The folder is small on purpose. It shows how Locus behaves. It is not evidence about retrieval quality on your documents; for that see [Benchmarks](benchmarks.md).

## 1. Ask a question and see why each result came back

```bash
locus --store locus-demo/.locus retrieve "what should I do if a deploy looks wrong?" --limit 3
```

```
[1] runbooks/deploy.md  >  If something looks wrong   (score 7.09, via bm25)
    Error rate above 2 percent for five minutes means roll back. Follow runbook RB-02:
    [[runbooks/rollback]].
    matched: look, wrong
```

Every result names its file and section. `locus explain <chunk_id> --query "..."` prints the full explanation as JSON (the chunk id comes from `retrieve --raw`). Its `narrative` field is the reason as a sentence:

```
Chunk from 'runbooks/deploy.md' (section: 'If something looks wrong'). Retrieved because:
BM25: terms [look, wrong] appear in this chunk.
```

What to notice: matched terms are word stems, so `looks` matches `look`. Stems can look odd: `deploi` covers deploy, deploys and deployed. The reason is computed from the index, not written by a model, so it is the same every time. The `score` is a BM25 score for this small folder; compare scores within one result list, not across folders.

## 2. Ask what was in force on a date

The folder holds two time-off policies. Without a date, both answer the question with the same score:

```bash
locus --store locus-demo/.locus retrieve "how many unused days can I carry over?" --limit 2
```

```
[1] handbook/time-off-2025.md  >  Carry over   (score 9.85, via bm25)
    You can carry over up to 3 unused days into the next year. Carried days must be used by 31 March.
[2] handbook/time-off-2026.md  >  Carry over   (score 9.85, via bm25)
    You can carry over up to 5 unused days into the next year. Carried days must be used by 30 June.
```

Add a date and only the policy that applied on that day comes back:

```bash
locus --store locus-demo/.locus retrieve "how many unused days can I carry over?" --limit 1 --in-force 2025-06-01
locus --store locus-demo/.locus retrieve "how many unused days can I carry over?" --limit 1 --in-force 2026-06-01
```

What to notice: this works from two header lines (frontmatter) at the top of the notes. `effective` is the date a note starts to apply, and `supersedes` names the note it replaces. Open `notes/handbook/time-off-2026.md` to see both. Locus does not guess dates from the text.

## 3. Follow a reference from one note to another

The incident report says the outage was fixed with runbook RB-03. A plain search for the question finds the report, but the runbook does not share enough of the question's words to reach the top five:

```bash
locus --store locus-demo/.locus retrieve "how did we fix the payment outage in February?"
```

Add `--read` and Locus reads the top passages, sees the IDs in them and searches once more:

```bash
locus --store locus-demo/.locus retrieve "how did we fix the payment outage in February?" --read
```

```
search 1: how did we fix the payment outage in February?
search 2: INC-07 RB-03
[1] incidents/2026-02-14-checkout-outage.md  >  INC-07: Checkout outage on 14 February 2026
[2] incidents/2026-02-14-checkout-outage.md  >  Fix
[3] meetings/2026-03-03-platform-weekly.md  >  Notes
[4] runbooks/rotate-api-keys.md  >  RB-03: Rotating third-party credentials   <-- found by the follow-up search
[5] runbooks/deploy.md  >  Before you deploy
```

What to notice: without a model, the loop follows ID-like tokens only (`RB-03`, `INC-07`, `ADR-002`), taken from the top three passages. It does not understand prose, and it helps only when one of those passages names the ID. Ask "how did we fix the checkout outage in February?" instead and the section that names RB-03 is no longer in the top three, so the runbook is not found. If your documents refer to each other by ticket, RFI or decision numbers, this is the case it helps with. Over MCP the same loop is the `locus_retrieve_read` tool.

## 4. Narrow a question to one kind of document

The same question, asked of everything, of the runbooks only and of the incident reports only:

```bash
locus --store locus-demo/.locus retrieve "what happens when a vendor credential expires?" --limit 3
locus --store locus-demo/.locus retrieve "what happens when a vendor credential expires?" --limit 2 --type runbook
locus --store locus-demo/.locus retrieve "what happens when a vendor credential expires?" --limit 2 --type incident
```

The first list mixes the runbook, the incident report and a meeting note. `--type runbook` returns the procedure. `--type incident` returns what went wrong last time.

What to notice: `type` is a frontmatter field in each note. Filters also take a path pattern (`--path "runbooks/*"`), tags, a date range and any other frontmatter field (`--meta status=accepted`). Filters are applied after ranking, so scores do not change.

## What this demo does not show

- Locus still matches words, not meanings. A built-in equivalent list lets some reworded questions through, so `vacation allowance` can find notes that say `annual leave`. The phrase has to appear as a phrase, so `vacation` does not match a note that only says `annual`. Words with no listed equivalent, such as `sabbatical stipend`, still return nothing. A store can add or disable pairs in `equivalents.txt`.
- The sample folder has 14 short notes. It says nothing about accuracy on your documents.
- Locus returns passages. It does not write an answer. Your agent or you read the passages.
- The demo uses the default keyword mode. The knowledge graph, hybrid re-rank and the optional dense re-rank are not part of it; see [features](features.md).

## Your turn

1. Ask your own question: `locus --store locus-demo/.locus retrieve "who is the final escalation?"`
2. Search for `vacation allowance`, then for `annual leave allowance`. The first question finds the time-off notes through the built-in equivalent `annual leave`. `locus explain` says that match used an equivalent, not the query's own words.
3. Search for `sabbatical stipend`. Nothing comes back, because neither word is in the notes and neither has a listed equivalent.
4. Give the index to your agent over MCP. Claude Code: `claude mcp add locus-demo -- uvx locus-rag mcp --store /absolute/path/to/locus-demo/.locus`. Then ask it: "Search the Lanternfish notes for how the February outage was fixed, and say why each result matched."
5. Do the same with a folder of your own: `locus --store ~/.locus index ~/notes`.

When you are done, delete the `locus-demo` folder.

## For maintainers

The four examples are data in [`locus/demo/__init__.py`](../locus/demo/__init__.py) (`EXAMPLES`). Each one states which note it expects first and which notes it expects to see or not see, and `tests/test_demo.py` checks that on every run. If a ranking change breaks an example, the test fails and the demo itself prints a note instead of teaching a wrong lesson. The demo fixes its own settings (keyword mode, default analyzer and chunking, Markdown files only), so `LOCUS_*` environment variables do not change it.

The install lines in this page, the README and `space/` name the released package (`uvx locus-rag@latest demo`, and `locus-rag==<version>` in `space/requirements.txt`). `tests/test_demo.py` fails if one of them goes back to installing from GitHub.
