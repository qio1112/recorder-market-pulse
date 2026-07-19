import asyncio

from main.llm import mcp_search


def test_mcp_search_loads_and_caches_only_the_search_tool(monkeypatch):
    captured = {}

    class FakeTool:
        def __init__(self, name):
            self.name = name

    class FakeClient:
        def __init__(self, config):
            captured["config"] = config
            captured["instances"] = captured.get("instances", 0) + 1

        async def get_tools(self):
            return [FakeTool("searxng_web_search"), FakeTool("web_url_read")]

    monkeypatch.setattr(mcp_search, "MultiServerMCPClient", FakeClient)
    search = mcp_search.SearxngMcpSearch(
        url="http://search-mcp:3000/mcp",
        auth_token="secret-token",
    )

    first = asyncio.run(search.get_tools())
    second = asyncio.run(search.get_tools())

    assert [tool.name for tool in first] == ["searxng_web_search"]
    assert second == first
    assert captured["instances"] == 1
    assert captured["config"]["searxng"]["transport"] == "http"
    assert captured["config"]["searxng"]["headers"] == {
        "Authorization": "Bearer secret-token"
    }


def test_mcp_search_requires_auth_token():
    search = mcp_search.SearxngMcpSearch(
        url="http://search-mcp:3000/mcp",
        auth_token="",
    )

    try:
        asyncio.run(search.get_tools())
        assert False, "Expected missing MCP token to fail"
    except RuntimeError as exc:
        assert "SEARXNG_MCP_AUTH_TOKEN" in str(exc)
