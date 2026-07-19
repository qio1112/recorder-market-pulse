"""Reusable LangChain agent workflows exposed by Market Pulse APIs."""

from __future__ import annotations

import asyncio
import os
import re
from datetime import datetime, timezone

from main.data_source.stock_news import get_default_news_symbols_from_file
from main.llm.agent_factory import AgentFactory, last_tool_calls
from main.llm.mcp_search import SEARCH_TOOL_NAME, SearxngMcpSearch
from main.llm.prompts import (
    CHAT_RECORD_PROMPT,
    HEALTH_PROMPT,
    MARKET_NEWS_PROMPT,
    RECORD_LABEL_PROMPT,
    RECORDER_CHAT_PROMPT,
    RELATED_CONTEXT_CHAT_PROMPT,
)
from main.llm.providers import ProviderRunner, load_provider_configs
from main.llm.schemas import (
    ChatAgentOutput,
    ChatRecordDraft,
    ChatRecordRequest,
    ChatRequest,
    ChatResponse,
    LlmHealthResponse,
    ProviderHealth,
    RecordLabelsOutput,
    RecordLabelsRequest,
    StockNewsRequest,
    StockNewsResponse,
    StockNewsSummary,
    StockNewsSymbolOutput,
)
from main.llm.security import AuthContext
from main.llm.tools import (
    QdrantRecordSearch,
    create_qdrant_search_tool,
)


GENERIC_LABELS = {
    "RECORD", "NOTE", "CONTENT", "SUMMARY", "USER", "CHAT", "DISCUSSION",
    "THE", "AND", "FOR", "WITH", "FROM", "THIS", "THAT", "ABOUT", "INTO",
    "ARE", "WAS", "WERE", "HAS", "HAVE", "WILL", "CAN", "COULD", "SHOULD",
    "WOULD", "WHAT", "WHEN", "WHERE", "WHICH", "THEIR", "THERE", "THESE",
    "THOSE", "USING", "USED", "CREATE", "GENERATE", "OUTPUT", "TITLE", "LABEL", "LABELS",
}

STOCK_NEWS_MAX_CONCURRENT_AGENTS = 4
EXPLICIT_RECORD_REQUEST = re.compile(
    r"\b(?:my|saved|stored|recorder)\s+(?:records?|notes?)\b|"
    r"\b(?:search|find|check|review|retrieve|use|get|from)\b.{0,30}\b(?:records?|recorder)\b",
    re.IGNORECASE,
)
PERSONAL_REFERENCE = re.compile(r"\b(?:i|me|my|mine|we|our|ours)\b", re.IGNORECASE)
PERSONAL_RECORD_TOPIC = re.compile(
    r"\b(?:trades?|traded|transactions?|portfolio|positions?|holdings?|activity|"
    r"decisions?|journal|history|notes?|plans?|goals?|opinions?|preferences?|"
    r"strategy|performance|risk tolerance|bought|purchased|sold)\b",
    re.IGNORECASE,
)


def _stock_news_agent_limit() -> int:
    try:
        configured = int(os.getenv("STOCK_NEWS_MAX_CONCURRENT_AGENTS", "4"))
    except ValueError:
        configured = STOCK_NEWS_MAX_CONCURRENT_AGENTS
    return max(1, min(configured, STOCK_NEWS_MAX_CONCURRENT_AGENTS))


def _messages(messages) -> list[dict[str, str]]:
    return [message.model_dump() for message in messages]


def _record_search_requested(messages) -> bool:
    latest_user_message = next(
        (message.content for message in reversed(messages) if message.role == "user"),
        "",
    )
    if EXPLICIT_RECORD_REQUEST.search(latest_user_message):
        return True
    return bool(
        PERSONAL_REFERENCE.search(latest_user_message)
        and PERSONAL_RECORD_TOPIC.search(latest_user_message)
    )


def _normalize_labels(labels: list[str], limit: int) -> list[str]:
    normalized: list[str] = []
    for label in labels:
        value = re.sub(r"[^A-Z0-9]+", "_", str(label).upper()).strip("_")
        if not value or len(value) > 30 or value in GENERIC_LABELS or value in normalized:
            continue
        normalized.append(value)
        if len(normalized) >= limit:
            break
    return normalized


class LlmWorkflowService:
    def __init__(
        self,
        *,
        agent_factory: AgentFactory | None = None,
        record_search: QdrantRecordSearch | None = None,
        web_search: SearxngMcpSearch | None = None,
    ):
        self.agent_factory = agent_factory or AgentFactory()
        self.record_search = record_search
        self.web_search = web_search or SearxngMcpSearch()

    async def chat(self, request: ChatRequest, auth: AuthContext) -> ChatResponse:
        mode = (request.chat_mode or "").strip().upper()
        force_records = mode in {"RECORD_AGENT", "RELATED_CONTEXT"} or request.include_related_records
        if force_records and auth.is_admin and self.record_search is None:
            raise RuntimeError("Qdrant record search is not configured")
        tools = await self.web_search.get_tools()
        record_search_enabled = (
            auth.is_admin
            and self.record_search is not None
            and (force_records or _record_search_requested(request.messages))
        )
        if record_search_enabled:
            tools.append(create_qdrant_search_tool(
                user_id=auth.user_id,
                search=self.record_search,
            ))
        prompt = (
            RELATED_CONTEXT_CHAT_PROMPT
            if force_records and auth.is_admin
            else RECORDER_CHAT_PROMPT
        )
        dated_prompt = (
            f"Today's date is {datetime.now().astimezone().date().isoformat()}.\n\n"
            f"{prompt}"
        )
        result = await self.agent_factory.ainvoke(
            messages=_messages(request.messages),
            system_prompt=dated_prompt,
            response_model=ChatAgentOutput,
            tools=tools,
            max_tokens=5000 if force_records else 8000,
        )
        payload = result.value
        output: ChatAgentOutput = payload["output"]
        tool_usages = []
        calls = last_tool_calls(payload["messages"], "search_records")
        if calls:
            queries = calls[-1].get("args", {}).get("queries", [])
            quoted = ", ".join(f"'{query}'" for query in queries)
            tool_usages.append(f"Used qdrant tool to search [{quoted}]")
        web_calls = last_tool_calls(payload["messages"], SEARCH_TOOL_NAME)
        if web_calls:
            query = web_calls[-1].get("args", {}).get("query", "")
            tool_usages.append(f"Used web search tool for '{query}'")
        return ChatResponse(
            reply=output.reply,
            tool_usages=tool_usages,
            provider=result.provider,
            model=result.model,
        )

    async def generate_labels(self, request: RecordLabelsRequest) -> RecordLabelsOutput:
        result = await self.agent_factory.ainvoke(
            messages=[{
                "role": "user",
                "content": (
                    f"Return no more than {request.max_labels} labels.\n\n"
                    f"Title:\n{request.title}\n\nContent:\n{request.content[:6000]}"
                ),
            }],
            system_prompt=RECORD_LABEL_PROMPT,
            response_model=RecordLabelsOutput,
            max_tokens=700,
        )
        output: RecordLabelsOutput = result.value["output"]
        return RecordLabelsOutput(labels=_normalize_labels(output.labels, request.max_labels))

    async def create_chat_record_draft(self, request: ChatRecordRequest) -> ChatRecordDraft:
        transcript = "\n\n".join(
            f"{message.role.upper()}: {message.content.strip()}"
            for message in request.messages
            if message.role != "system" and message.content.strip()
        )
        result = await self.agent_factory.ainvoke(
            messages=[{"role": "user", "content": transcript[:10000]}],
            system_prompt=CHAT_RECORD_PROMPT,
            response_model=ChatRecordDraft,
            max_tokens=5000,
        )
        output: ChatRecordDraft = result.value["output"]
        return output.model_copy(
            update={
                "title": output.title.strip().rstrip(".!?:;")[:90],
                "summary": output.summary.strip(),
                "labels": _normalize_labels(output.labels, 5),
            }
        )

    async def summarize_stock_news(self, request: StockNewsRequest) -> StockNewsResponse:
        symbols = request.symbols or get_default_news_symbols_from_file()
        cleaned = list(dict.fromkeys(symbol.strip().upper() for symbol in symbols if symbol.strip()))
        search_tools = await self.web_search.get_tools()
        concurrency = min(request.max_workers, _stock_news_agent_limit())
        semaphore = asyncio.Semaphore(concurrency)

        async def summarize_symbol(symbol: str):
            async with semaphore:
                result = await self.agent_factory.ainvoke(
                    messages=[{
                        "role": "user",
                        "content": (
                            f"Today is {datetime.now(timezone.utc).date().isoformat()}. "
                            f"Summarize current news for {symbol}. Use no more than "
                            f"{request.max_news_per_symbol} search results."
                        ),
                    }],
                    system_prompt=MARKET_NEWS_PROMPT,
                    response_model=StockNewsSymbolOutput,
                    tools=search_tools,
                    max_tokens=3000,
                )
            output: StockNewsSymbolOutput = result.value["output"]
            articles = output.articles[:request.max_news_per_symbol]
            summary = StockNewsSummary(
                symbol=symbol,
                summary=output.summary.strip(),
                article_count=len(articles),
                articles=articles,
            )
            return summary, result.provider, result.model

        results = await asyncio.gather(*(summarize_symbol(symbol) for symbol in cleaned))
        return StockNewsResponse(
            generated_at=datetime.now(timezone.utc),
            summaries=[item[0] for item in results],
            provider=results[0][1] if results else None,
            model=results[0][2] if results else None,
        )


async def check_provider_health() -> LlmHealthResponse:
    health: list[ProviderHealth] = []
    selected_provider = None
    selected_model = None
    for config in load_provider_configs():
        if not config.enabled:
            health.append(ProviderHealth(
                provider=config.name,
                model=config.model,
                available=False,
                detail="not configured",
            ))
            continue
        factory = AgentFactory(ProviderRunner([config]))
        try:
            result = await factory.ainvoke(
                messages=[{"role": "user", "content": HEALTH_PROMPT}],
                system_prompt=HEALTH_PROMPT,
                response_model=ChatAgentOutput,
                max_tokens=20,
            )
            health.append(ProviderHealth(provider=result.provider, model=result.model, available=True))
            if selected_provider is None:
                selected_provider, selected_model = result.provider, result.model
        except Exception as exc:
            health.append(ProviderHealth(
                provider=config.name,
                model=config.model,
                available=False,
                detail=type(exc).__name__,
            ))
    return LlmHealthResponse(
        available=selected_provider is not None,
        selected_provider=selected_provider,
        selected_model=selected_model,
        providers=health,
    )
