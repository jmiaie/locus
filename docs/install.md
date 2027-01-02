# Install or upgrade

How to install the newest Locus release, or upgrade one you already have. Back to the [README](../README.md).

These commands were checked against PyPI `locus-rag` 1.7.0.

```bash
uv tool install --upgrade locus-rag     # install or upgrade the locus / locus-rag commands
pip install -U locus-rag                # same, into the current Python environment
uvx locus-rag@latest --version          # run the newest release with nothing installed
```

After `uv tool install` or `pip install`, `locus --version` prints the installed release (for 1.7.0: `locus 1.7.0`).

## MCP clients

Give the client this server command so a start asks for the newest release:

```bash
uvx locus-rag@latest mcp --store /path/to/.locus
```

Claude Code: `claude mcp add locus -- uvx locus-rag@latest mcp --store /path/to/.locus`. Other clients: [README Install](../README.md#install).

## Why `@latest`

[uv's tool documentation](https://docs.astral.sh/uv/concepts/tools/) says `uvx` uses the latest release on the first run, then keeps that cached copy until a different version is requested, the cache is pruned, or the cache is refreshed. `@latest` refreshes the cache. If Locus was installed with `uv tool install`, `uvx locus-rag` uses that installed version unless `@latest` or `--isolated` is passed.

Pin a release, for example `uvx locus-rag@1.7.0 mcp --store /path/to/.locus`, when a setup must stay on one version. The tradeoff: `@latest` can download a new release at client start; a pin stays put until you change it.

Clients that install from the [MCP Registry](https://registry.modelcontextprotocol.io/?q=io.github.jmiaie/locus) use the package version published in [`server.json`](../server.json). That pin moves when a new registry version is published.

## Optional extras with uvx

The dense re-rank extra, asking for the newest release:

```bash
uvx --from "locus-rag[dense-lite]@latest" locus-rag mcp --store /path/to/.locus --rerank dense
```

`locus-rag@latest[dense-lite]` is not a valid uv requirement. Put `@latest` after the extra: `locus-rag[dense-lite]@latest`.
