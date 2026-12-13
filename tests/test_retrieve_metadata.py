"""locus_retrieve hits carry frontmatter date/tags; tool metadata cross-references."""
import pytest

from locus.core import LocusEngine, result_metadata
from locus.mcp.server import _call_tool
from locus.mcp.tools import CORE_TOOLS, TOOL_ANNOTATIONS, TOOLS


@pytest.fixture()
def engine(tmp_path):
    d = tmp_path / "docs"
    d.mkdir()
    (d / "dated.md").write_text("---\ndate: 2026-12-01\ntags: [ops, Runbook]\n---\n# Pump\n\nThe pump valve was replaced.\n")
    (d / "plain.md").write_text("# Valve\n\nA second valve note without frontmatter.\n")
    eng = LocusEngine(store_path=tmp_path / ".locus")
    eng.index(d)
    return eng


@pytest.mark.parametrize("args", [{}, {"mode": "hybrid"}, {"parent": "section"}, {"full_content": True}])
def test_retrieve_results_include_date_and_tags(engine, args):
    res = _call_tool("locus_retrieve", {"query": "valve", "track": False, **args}, engine=engine)["results"]
    by_doc = {r["doc_path"]: r for r in res}
    dated, plain = by_doc["dated.md"], by_doc["plain.md"]
    assert dated["date"] == "2026-12-01" and dated["tags"] == ["ops", "Runbook"]
    assert "date" not in plain and "tags" not in plain
    for r in res:  # existing fields unchanged
        assert {"chunk_id", "doc_path", "score", "provenance", "content", "entities"} <= set(r)


def test_result_metadata_forms():
    assert result_metadata({}) == {}
    assert result_metadata({"date": "'2026-01-02'", "tags": "a, b #c"}) == {"date": "2026-01-02", "tags": ["a", "b", "c"]}
    assert result_metadata({"tags": ["x", "x", "y"]}) == {"tags": ["x", "y"]}
    assert result_metadata({"tags": "[]"}) == {}


def test_index_description_marks_full_profile_tools():
    desc = TOOLS["locus_index"]["description"]
    for tool in ("locus_diff", "locus_sync", "locus_ingest_github", "locus_ingest_ompa"):
        assert tool not in CORE_TOOLS
        assert f"{tool} (requires --profile full)" in desc


def test_retrieve_read_hint_matches_its_network_use():
    ann = TOOL_ANNOTATIONS["locus_retrieve_read"]
    assert ann["readOnlyHint"] is True
    # llm defaults to false, but llm=true reaches the network, so the tool-level hint stays true.
    assert ann["openWorldHint"] is True
    assert TOOLS["locus_retrieve_read"]["input_schema"]["properties"]["llm"]["default"] is False
    assert "Offline by default" in TOOLS["locus_retrieve_read"]["description"]
