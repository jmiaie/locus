# Locus — notes for agents

Follow [CLAUDE.md](CLAUDE.md) for architecture and [CONTRIBUTING.md](CONTRIBUTING.md) for style.

## Public descriptions and releases

The README tagline is **Search your documents, and see why.** Keep `pyproject.toml` `description`, `server.json` `description`, and the CLI `--help` text in line with that pitch.

On a release, follow [docs/RELEASING.md](docs/RELEASING.md). Update every version field listed there, including `server.json` (republish to the MCP Registry with `mcp-publisher` only when publishing), the README, CHANGELOG, PyPI metadata, `space/requirements.txt`, and the companion OMPA cross-links.

`tests/test_release_sync.py` fails if the version or key descriptions drift between `pyproject.toml`, `server.json`, `locus.core.__version__`, and the docs. Run it with the rest of the suite: `pytest tests/ -q`.

Install and upgrade commands live in the README section **Install or upgrade** and in [docs/install.md](docs/install.md). MCP setup examples use `uvx locus-rag@latest mcp ...` so a client start asks for the newest release.
