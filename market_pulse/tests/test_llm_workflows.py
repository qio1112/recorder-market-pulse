import asyncio

from main.llm.providers import ProviderResult
from main.llm.schemas import (
    ChatAgentOutput,
    ChatMessage,
    ChatRecordDraft,
    ChatRecordRequest,
    ChatRequest,
    NewsArticle,
    RecordLabelsOutput,
    RecordLabelsRequest,
    StockNewsRequest,
    StockNewsSymbolOutput,
)
from main.llm.security import AuthContext
from main.llm.workflows import LlmWorkflowService


class FakeAgentFactory:
    def __init__(self, output):
        self.output = output
        self.calls = []

    async def ainvoke(self, **kwargs):
        self.calls.append(kwargs)
        return ProviderResult(
            value={"output": self.output, "messages": []},
            provider="fake",
            model="fake-model",
        )


class FakeWebSearch:
    class Tool:
        name = "searxng_web_search"

    def __init__(self):
        self.tool = self.Tool()
        self.call_count = 0

    async def get_tools(self):
        self.call_count += 1
        return [self.tool]


def test_direct_chat_uses_shared_agent_factory_without_qdrant():
    factory = FakeAgentFactory(ChatAgentOutput(reply="answer"))
    web_search = FakeWebSearch()
    service = LlmWorkflowService(agent_factory=factory, web_search=web_search)

    response = asyncio.run(service.chat(
        ChatRequest(messages=[ChatMessage(role="user", content="hello")]),
        AuthContext(user_id="42", username="admin", scope="llm"),
    ))

    assert response.reply == "answer"
    assert response.provider == "fake"
    assert factory.calls[0]["tools"] == [web_search.tool]
    assert factory.calls[0]["system_prompt"].startswith("Today's date is ")
    assert "Use searxng_web_search for objective public facts" in factory.calls[0]["system_prompt"]


def test_admin_chat_receives_web_and_private_record_tools():
    factory = FakeAgentFactory(ChatAgentOutput(reply="answer"))
    web_search = FakeWebSearch()
    service = LlmWorkflowService(
        agent_factory=factory,
        record_search=object(),
        web_search=web_search,
    )

    asyncio.run(service.chat(
        ChatRequest(messages=[ChatMessage(role="user", content="Find my recent trade")]),
        AuthContext(
            user_id="42",
            username="admin",
            is_admin=True,
            scope="llm",
        ),
    ))

    assert [tool.name for tool in factory.calls[0]["tools"]] == [
        "searxng_web_search",
        "search_records",
    ]


def test_admin_general_opinion_does_not_receive_record_tool():
    factory = FakeAgentFactory(ChatAgentOutput(reply="answer"))
    web_search = FakeWebSearch()
    service = LlmWorkflowService(
        agent_factory=factory,
        record_search=object(),
        web_search=web_search,
    )

    asyncio.run(service.chat(
        ChatRequest(messages=[ChatMessage(role="user", content="Should I buy AAPL?")]),
        AuthContext(user_id="42", username="admin", is_admin=True, scope="llm"),
    ))

    assert factory.calls[0]["tools"] == [web_search.tool]


def test_admin_explicit_record_request_receives_record_tool():
    factory = FakeAgentFactory(ChatAgentOutput(reply="answer"))
    service = LlmWorkflowService(
        agent_factory=factory,
        record_search=object(),
        web_search=FakeWebSearch(),
    )

    asyncio.run(service.chat(
        ChatRequest(messages=[ChatMessage(
            role="user",
            content="What do my saved records say about Apple?",
        )]),
        AuthContext(user_id="42", username="admin", is_admin=True, scope="llm"),
    ))

    assert [tool.name for tool in factory.calls[0]["tools"]] == [
        "searxng_web_search",
        "search_records",
    ]


def test_label_workflow_normalizes_and_filters_structured_output():
    factory = FakeAgentFactory(RecordLabelsOutput(labels=["aapl", "chat", "risk management"]))
    service = LlmWorkflowService(agent_factory=factory)

    response = asyncio.run(service.generate_labels(
        RecordLabelsRequest(title="Apple", content="Position notes", maxLabels=3)
    ))

    assert response.labels == ["AAPL", "RISK_MANAGEMENT"]


def test_chat_record_workflow_returns_clean_structured_draft():
    factory = FakeAgentFactory(ChatRecordDraft(
        title="Portfolio review.",
        summary="Reviewed the portfolio.",
        labels=["portfolio", "chat"],
    ))
    service = LlmWorkflowService(agent_factory=factory)

    response = asyncio.run(service.create_chat_record_draft(ChatRecordRequest(
        messages=[ChatMessage(role="user", content="Review my portfolio")]
    )))

    assert response.title == "Portfolio review"
    assert response.summary == "Reviewed the portfolio."
    assert response.labels == ["PORTFOLIO"]


def test_stock_news_runs_one_search_agent_per_symbol_and_preserves_order():
    class SequentialAgentFactory:
        def __init__(self):
            self.calls = []
            self.outputs = [
                StockNewsSymbolOutput(
                    summary="Apple released an update.",
                    articles=[NewsArticle(title="Apple update", link="https://a.example")],
                ),
                StockNewsSymbolOutput(
                    summary="Microsoft announced results.",
                    articles=[NewsArticle(title="Microsoft results", link="https://m.example")],
                ),
            ]

        async def ainvoke(self, **kwargs):
            self.calls.append(kwargs)
            return ProviderResult(
                value={"output": self.outputs.pop(0), "messages": []},
                provider="fake",
                model="fake-model",
            )

    factory = SequentialAgentFactory()
    web_search = FakeWebSearch()
    service = LlmWorkflowService(agent_factory=factory, web_search=web_search)

    response = asyncio.run(service.summarize_stock_news(StockNewsRequest(
        symbols=["aapl", "MSFT"],
        max_news_per_symbol=3,
    )))

    assert [summary.symbol for summary in response.summaries] == ["AAPL", "MSFT"]
    assert len(factory.calls) == 2
    assert "AAPL" in factory.calls[0]["messages"][0]["content"]
    assert "MSFT" in factory.calls[1]["messages"][0]["content"]
    assert all(
        call["tools"][0].name == "searxng_web_search"
        for call in factory.calls
    )
    assert all(
        call["response_model"] is StockNewsSymbolOutput
        for call in factory.calls
    )


def test_stock_news_concurrency_uses_environment_limit(monkeypatch):
    class ConcurrentAgentFactory:
        def __init__(self):
            self.active = 0
            self.max_active = 0

        async def ainvoke(self, **kwargs):
            self.active += 1
            self.max_active = max(self.max_active, self.active)
            await asyncio.sleep(0.01)
            symbol = kwargs["messages"][0]["content"].split(" for ", 1)[1].split(".", 1)[0]
            self.active -= 1
            return ProviderResult(
                value={
                    "output": StockNewsSymbolOutput(summary=f"Summary for {symbol}."),
                    "messages": [],
                },
                provider="fake",
                model="fake-model",
            )

    monkeypatch.setenv("STOCK_NEWS_MAX_CONCURRENT_AGENTS", "2")
    factory = ConcurrentAgentFactory()
    service = LlmWorkflowService(agent_factory=factory, web_search=FakeWebSearch())

    response = asyncio.run(service.summarize_stock_news(StockNewsRequest(
        symbols=["AAPL", "MSFT", "AMD", "NVDA"],
        max_workers=4,
    )))

    assert factory.max_active == 2
    assert [summary.symbol for summary in response.summaries] == [
        "AAPL", "MSFT", "AMD", "NVDA",
    ]
