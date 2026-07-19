"""Load the SearXNG search tool from its HTTP MCP service."""

from __future__ import annotations

import asyncio
import os

from langchain_core.tools import BaseTool
from langchain_mcp_adapters.client import MultiServerMCPClient


SEARCH_TOOL_NAME = "searxng_web_search"


class SearxngMcpSearch:
    def __init__(self, *, url: str | None = None, auth_token: str | None = None):
        self.url = url or os.getenv(
            "SEARXNG_MCP_URL",
            "http://searxng-mcp:3000/mcp",
        )
        self.auth_token = (
            os.getenv("SEARXNG_MCP_AUTH_TOKEN")
            if auth_token is None
            else auth_token
        )
        self._client: MultiServerMCPClient | None = None
        self._tools: tuple[BaseTool, ...] | None = None
        self._load_lock = asyncio.Lock()

    async def get_tools(self) -> list[BaseTool]:
        if self._tools is not None:
            return list(self._tools)
        if not self.auth_token:
            raise RuntimeError("SEARXNG_MCP_AUTH_TOKEN is not configured")

        async with self._load_lock:
            if self._tools is None:
                # The MCP adapter keeps transport details outside agent workflows.
                self._client = MultiServerMCPClient({
                    "searxng": {
                        "transport": "http",
                        "url": self.url,
                        "headers": {
                            "Authorization": f"Bearer {self.auth_token}",
                        },
                    }
                })
                available = await self._client.get_tools()
                self._tools = tuple(
                    tool for tool in available if tool.name == SEARCH_TOOL_NAME
                )
                if not self._tools:
                    raise RuntimeError(
                        f"SearXNG MCP did not expose {SEARCH_TOOL_NAME}"
                    )
        return list(self._tools)
