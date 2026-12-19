"""The search tests inside the memory container (the note search benchmark and the quality checks). The kit sends this file to
`python -` in the container, with one first line `CASES = [...]` ({id, request} only).

One MCP server, as an agent session has: a first search loads the embedding model (first_ms, not counted), then one
bm_search for each case with the agents' arguments (project main, the default mode). The last stdout line is
`EVAL-RESULT {json}`: the Basic Memory version, the embedding model, first_ms, and for each case its ranked note paths
(first hit of each file) and its time in ms.
"""
import asyncio
import json
import os
import time

import basic_memory
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

CASES = globals().get("CASES", [])          # set by the first line that the kit adds
PAGE = 10


def paths(text):
    """The ranked note paths of a JSON search answer, each file once."""
    found = []
    for item in json.loads(text).get("results") or []:
        path = item.get("file_path")
        if path and path not in found:
            found.append(path)
    return found


async def search(client, query):
    start = time.perf_counter()
    answer = await client.call_tool("bm_search", {"query": query, "project": "main", "output_format": "json",
                                                  "page_size": PAGE})
    ms = round((time.perf_counter() - start) * 1000, 1)
    return paths(answer.content[0].text), ms


def model():
    """The embedding provider and model of the Basic Memory config, or "?"."""
    try:
        from basic_memory.config import ConfigManager
        config = ConfigManager().config
        return f"{config.semantic_embedding_provider} {config.semantic_embedding_model}"
    except Exception:  # an older or newer Basic Memory: the result keeps "?"
        return "?"


async def main():
    params = StdioServerParameters(command="basic-memory", args=["mcp"], env=dict(os.environ))
    async with stdio_client(params) as (reader, writer), ClientSession(reader, writer) as client:
        await client.initialize()
        _, first_ms = await search(client, "warm up")
        out = []
        for case in CASES:
            found, ms = await search(client, case["request"])
            out.append({"id": case["id"], "paths": found, "ms": ms})
    answer = {"basic_memory": getattr(basic_memory, "__version__", "?"), "model": model(), "first_ms": first_ms,
              "cases": out}
    print("EVAL-RESULT " + json.dumps(answer))


asyncio.run(main())
