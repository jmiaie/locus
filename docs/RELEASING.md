# Releasing Locus

Checklist for a new release. The README and the current package behaviour are the source of truth for public wording. Do not invent benchmark numbers; copy them from `docs/benchmarks.md` and `benchmarks/README.md`.

`tests/test_release_sync.py` fails if the version or the key descriptions drift. Run `pytest tests/test_release_sync.py tests/test_locus.py::test_readme_version_matches_code tests/test_locus.py::test_server_json_matches_package -q` before tagging.

This repository does not publish by itself. Tagging `v*.*.*` starts `.github/workflows/publish.yml` (PyPI). The MCP Registry, the Hugging Face Space, GitHub repo settings, and the companion OMPA repo are separate steps.

## In this repository

1. **Version fields, all the same string**
   - `locus/core.py` → `__version__`
   - `pyproject.toml` → `[project] version`
   - `server.json` → top-level `version` and `packages[0].version`
   - README version badge (`version-X.Y.Z-blue`)
   - `CHANGELOG.md` → new `## [X.Y.Z]` heading; leave `[Unreleased]` empty of shipped notes
   - `docs/releases/vX.Y.Z.md`
   - `space/requirements.txt` → `locus-rag==X.Y.Z` (exact pin)
   - README and docs pins that name the current release, for example `locus-rag@1.7.1` in upgrade notes
2. **PyPI metadata** (`pyproject.toml`)
   - `description` matches the README tagline (`Search your documents, and see why.`)
   - `readme = "README.md"` so the PyPI long description is the README at publish time
   - project URLs still resolve
3. **`server.json`**
   - `description` still matches the README pitch (search, see why, no LLM by default)
   - package identifier stays `locus-rag`, transport `stdio`
4. **README**
   - tagline, version badge, MCP tool-count badge, install commands, benchmark line
   - [Install or upgrade](../README.md#install-or-upgrade): `uv tool install --upgrade locus-rag`, `pip install -U locus-rag`, `uvx locus-rag@latest ...`
   - MCP examples use `uvx locus-rag@latest mcp ...` unless a pin is intentional
5. **Install docs**
   - [docs/install.md](install.md) names the current release in the "checked against" line
   - [docs/cli.md](cli.md) still points at the install page
6. **Other docs**
   - `docs/tools.md` tool count and table match `locus.mcp.tools.TOOLS`
   - `docs/demo.md`, `docs/locus-vs-ompa.md`, `docs/features.md`, `docs/benchmarks.md` match current commands and published numbers
   - `CONTRIBUTING.md`, `CLAUDE.md`, `AGENTS.md` still point at this checklist and the drift check
7. **Hugging Face demo sources** (`space/`)
   - `requirements.txt` pin, `DEPLOY.md` pin sentence, `app.py` / `README.md` install lines
8. Run the full test suite locally: `pytest tests/ -q`

## After the git tag (outside this repository)

Do these only when you mean to publish. This checklist does not do them.

1. **PyPI** — confirm `locus-rag` on PyPI shows the new version, the new summary, and the README. The summary comes from `pyproject.toml` `description` at publish time.
2. **MCP Registry** — republish with `mcp-publisher` from the updated `server.json` (`mcp-publisher publish`). Confirm `io.github.jmiaie/locus` lists the new version and description.
3. **GitHub repo About** — description, homepage, topics. These are repository settings, not files.
4. **Docs site** — Locus has no GitHub Pages site (`has_pages` is false). If one is added later, publish it from the same docs as this repo.
5. **Hugging Face Space** — upload `space/` to `jmiaie/locus-demo` after the pin is on PyPI. See [space/DEPLOY.md](../space/DEPLOY.md). Merging this repo does not change the live Space.
6. **Companion OMPA repo** — update cross-links and any Locus version, command, or docs-site wording in [jmiaie/ompa](https://github.com/jmiaie/ompa) (README, `docs/ompa-vs-locus.md`, and the OMPA docs site at https://jmiaie.github.io/ompa/).
7. **Glama / other listings** — `glama.json` names the maintainer; listing text lives on those sites.

## What the drift check covers

`tests/test_release_sync.py` reads the files in this checkout. It does not call PyPI, the registry, GitHub, or Hugging Face. After a release, those live surfaces can still lag until the steps above are done.
