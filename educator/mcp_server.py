"""Read-only MCP server exposing the same real retrieval implementation."""
import os
from pathlib import Path

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from educator.retrieval import Retriever

ROOT = Path(__file__).resolve().parents[1]


def index_path() -> Path:
    selected = Path(os.environ.get("EDUCATOR_INDEX", ".educator/index.json"))
    return selected if selected.is_absolute() else ROOT / selected


def create_server() -> MCPServer:
    server = MCPServer("educator-books")

    def retrieve() -> Retriever:
        try:
            return Retriever(index_path())
        except (OSError, ValueError, KeyError) as exc:
            raise ToolError("书籍索引不可用或原文已改变；请重新建立索引") from exc

    @server.tool()
    def search_book(query: str, top_k: int = 4) -> list[dict]:
        """Search only the configured book index; return original text and line citations."""
        try:
            return retrieve().search(query, top_k)
        except ValueError as exc:
            raise ToolError(str(exc)) from exc

    @server.tool()
    def get_evidence(chunk_id: str) -> dict:
        """Get one indexed evidence chunk by ID. Arbitrary file paths are not accepted."""
        try:
            return retrieve().get_chunk(chunk_id)
        except ValueError as exc:
            raise ToolError(str(exc)) from exc

    @server.tool()
    def list_books() -> list[dict]:
        """List explicitly indexed books and their content fingerprints."""
        return retrieve().documents

    return server


if __name__ == "__main__":
    create_server().run(transport="stdio")
