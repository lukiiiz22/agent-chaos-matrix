"""Real Pydantic AI tool dispatch and MCP transport. TestModel needs no API key."""

import json
import os

os.environ["PYDANTIC_AI_NO_BANNER"] = "1"
os.environ["PYDANTIC_AI_NO_VERSION_CHECK"] = "1"

from mcp.client import Client
from mcp.server import MCPServer
from pydantic_ai import Agent
from pydantic_ai.models.test import TestModel

from agent_chaos_matrix import Context, ToolFailure


async def review(ctx: Context, job: dict, *, strict: bool):
    server = MCPServer("synthetic-handbook")

    @server.tool()
    def fetch_revision(document: str) -> dict[str, int]:
        return {"revision": job["versions"][document]}

    async with Client(server) as client:

        async def lookup():
            response = await client.call_tool("fetch_revision", {"document": job["document"]})
            return response.structured_content

        query = ctx.wrap("mcp.fetch", lookup, ms=12)
        agent = Agent(TestModel(call_tools=["check_document"]))

        @agent.tool_plain
        async def check_document() -> str:
            try:
                result = await query()
            except ToolFailure:
                return "review"
            if strict and (not result or result.get("revision") != job["required"]):
                return "review"
            ctx.write("publish", result, key=job["document"])
            return "published"

        result = await agent.run("Check the document and return the decision.")
        return json.loads(result.output)["check_document"]
