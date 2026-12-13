"""Verify an actual stdio MCP handshake and tools, without any LLM calls."""
import asyncio
import json
import os
from pathlib import Path
import sys

from mcp import ClientSession, StdioServerParameters, stdio_client

ROOT = Path(__file__).resolve().parents[1]


async def check() -> None:
    environment = dict(os.environ)
    environment.setdefault("EDUCATOR_INDEX", str(ROOT / ".educator" / "index.json"))
    parameters = StdioServerParameters(command=sys.executable, args=["-m", "educator.mcp_server"],
                                       cwd=str(ROOT), env=environment)
    async with stdio_client(parameters) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            names = {tool.name for tool in (await session.list_tools()).tools}
            assert names == {"list_books", "search_book", "get_evidence"}, names
            books = await session.call_tool("list_books", {})
            assert not books.is_error
            search = await session.call_tool("search_book", {"query": "需求", "top_k": 2})
            assert not search.is_error
            contents = [json.loads(item.text) for item in search.content if item.type == "text"]
            # SDK can emit a single JSON list or one text block per item.
            items = contents[0] if len(contents) == 1 and isinstance(contents[0], list) else contents
            assert items and items[0]["start_line"] >= 1
            chunk = await session.call_tool("get_evidence", {"chunk_id": items[0]["id"]})
            assert not chunk.is_error
            invalid = await session.call_tool("get_evidence", {"chunk_id": "../../.env"})
            assert invalid.is_error
            print("MCP stdio handshake + list/search/evidence + invalid ID rejection: PASS")


if __name__ == "__main__":
    asyncio.run(asyncio.wait_for(check(), timeout=30))
