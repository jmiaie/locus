"""Locus as OpenAI Agents SDK function tools.  No API key needed.

    pip install "locus-rag[openai-agents]"
    python examples/integrations/openai_agents_tool.py

This script builds an Agent with the two tools and calls the tools directly,
the way the SDK would after a model asks for them.  Running the agent itself
(``Runner.run_sync(agent, "...")``) needs a model and an API key, so the script
stops before that.
"""

import asyncio
import inspect
import json

from _notes import quickstart_engine

from agents import Agent
from agents.tool_context import ToolContext

from locus.integrations.openai_agents import locus_explain_tool, locus_search_tool

engine = quickstart_engine()
search = locus_search_tool(engine, limit=3)
explain = locus_explain_tool(engine)
agent = Agent(
    name="docs",
    instructions="Answer from the docs. Cite doc_path for every claim.",
    tools=[search, explain],
)
print("agent tools:", [tool.name for tool in agent.tools])


def call(tool, **arguments) -> str:
    raw = json.dumps(arguments)
    wanted = {"tool_name": tool.name, "tool_call_id": "example", "tool_arguments": raw}
    params = inspect.signature(ToolContext).parameters
    ctx = ToolContext(context=None, **{k: v for k, v in wanted.items() if k in params})
    return asyncio.run(tool.on_invoke_tool(ctx, raw))


passages = json.loads(call(search, query="how are JWT tokens validated?"))
for passage in passages:
    print(f"{passage['doc_path']}  via={passage['provenance']}  score={passage['score']:.4f}")
    print(f"  why: {passage['explanation']}")

detail = json.loads(call(explain, chunk_id=passages[0]["chunk_id"], query="JWT"))
print("matched terms:", detail["bm25_matched_terms"])
