"""Fail if version or key public descriptions drift across the release surfaces."""

from __future__ import annotations

import json
import re
import tomllib
from pathlib import Path

from locus.core import __version__
from locus.mcp.tools import TOOLS

ROOT = Path(__file__).resolve().parent.parent
TAGLINE = "Search your documents, and see why."
STALE_SUMMARY = "Vectorless RAG with MCP"


def _read(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


def test_version_fields_match():
    pyproject = tomllib.loads(_read("pyproject.toml"))
    manifest = json.loads(_read("server.json"))
    readme = _read("README.md")
    changelog = _read("CHANGELOG.md")
    space_req = _read("space/requirements.txt")

    assert pyproject["project"]["version"] == __version__
    assert manifest["version"] == __version__
    assert manifest["packages"][0]["version"] == __version__
    assert f"version-{__version__}-blue" in readme
    assert f"## [{__version__}]" in changelog
    assert (ROOT / "docs" / "releases" / f"v{__version__}.md").is_file()
    assert re.search(rf"^locus-rag=={re.escape(__version__)}\s*$", space_req, re.M)


def test_key_descriptions_match_readme():
    pyproject = tomllib.loads(_read("pyproject.toml"))
    manifest = json.loads(_read("server.json"))
    readme = _read("README.md")
    summary = pyproject["project"]["description"]
    registry = manifest["description"]

    assert TAGLINE in readme
    assert summary.startswith(TAGLINE)
    assert STALE_SUMMARY not in summary
    assert "see why" in registry.lower()
    assert "markdown" not in registry.lower()
    assert STALE_SUMMARY not in registry
    assert TAGLINE.split(",")[0] in registry  # "Search your documents"


def test_docs_name_the_current_release_and_install_commands():
    readme = _read("README.md")
    install = _read("docs/install.md")
    releasing = _read("docs/RELEASING.md")
    tools = _read("docs/tools.md")

    for text in (readme, install):
        assert "uv tool install --upgrade locus-rag" in text
        assert "pip install -U locus-rag" in text
        assert "uvx locus-rag@latest" in text
    assert "uvx locus-rag@latest mcp" in readme
    assert __version__ in install
    assert "mcp-publisher" in releasing
    assert "docs/install.md" in releasing
    assert "OMPA" in releasing
    assert f"{len(TOOLS)} MCP tools" in tools or f"the {len(TOOLS)} MCP tools" in tools
    assert f"MCP%20tools-{len(TOOLS)}" in readme


def test_agent_notes_point_at_the_drift_check():
    for rel in ("CONTRIBUTING.md", "CLAUDE.md", "AGENTS.md"):
        text = _read(rel)
        assert "test_release_sync.py" in text
        assert "RELEASING.md" in text
