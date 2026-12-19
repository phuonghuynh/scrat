"""The smoke test of the MCP server, inside its container: `scrat memory test` sends this file to `python -`.

It needs no note: it checks that the server starts, that it gives the tools the hooks use, and that a search
gives a JSON answer.
"""
import asyncio
import json
import os

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

TOOLS = {"bm_read", "bm_search", "bm_write"}


async def test():
    params = StdioServerParameters(command="basic-memory", args=["mcp"], env=dict(os.environ))
    async with stdio_client(params) as (reader, writer), ClientSession(reader, writer) as client:
        await client.initialize()
        names = {tool.name for tool in (await client.list_tools()).tools}
        assert TOOLS <= names, f"missing tools: {sorted(TOOLS - names)}"
        answer = await client.call_tool("bm_search", {"query": "scrat smoke test", "project": "main",
                                                      "output_format": "json", "page_size": 1})
        json.loads(answer.content[0].text)
    print("Verified the Basic Memory MCP server: tools and search")


asyncio.run(test())
