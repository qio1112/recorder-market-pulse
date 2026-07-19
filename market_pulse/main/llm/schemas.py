"""Pydantic contracts shared by Market Pulse LLM agents and APIs."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class ApiModel(BaseModel):
    model_config = ConfigDict(populate_by_name=True, extra="forbid")


class ChatMessage(ApiModel):
    role: Literal["system", "user", "assistant"]
    content: str = Field(min_length=1)


class ChatRequest(ApiModel):
    messages: list[ChatMessage] = Field(min_length=1)
    chat_mode: str | None = Field(default=None, alias="chatMode")
    include_related_records: bool = Field(default=False, alias="includeRelatedRecords")


class ChatAgentOutput(ApiModel):
    reply: str = Field(min_length=1)


class ChatResponse(ApiModel):
    reply: str
    tool_usages: list[str] = Field(default_factory=list, alias="toolUsages")
    provider: str | None = None
    model: str | None = None


class RecordLabelsRequest(ApiModel):
    title: str = ""
    content: str = ""
    max_labels: int = Field(default=8, ge=1, le=12, alias="maxLabels")


class RecordLabelsOutput(ApiModel):
    labels: list[str] = Field(default_factory=list, max_length=12)


class ChatRecordRequest(ApiModel):
    messages: list[ChatMessage] = Field(min_length=1)


class ChatRecordDraft(ApiModel):
    title: str = Field(min_length=1, max_length=90)
    summary: str = Field(min_length=1)
    labels: list[str] = Field(default_factory=list, max_length=5)
    source: Literal["llm_chat"] = "llm_chat"


class SearchRecordsInput(ApiModel):
    queries: list[str] = Field(min_length=1, max_length=5)
    limit: int = Field(default=10, ge=1, le=10)


class RecordChunk(ApiModel):
    record_id: str
    title: str
    created_at: datetime | None = None
    modified_at: datetime | None = None
    score: float | None = None
    possibly_outdated: bool = False
    text: str


class NewsArticle(ApiModel):
    title: str = ""
    publisher: str = ""
    link: str = ""
    publish_time: int | str | None = None
    summary: str = ""


class StockNewsSummary(ApiModel):
    symbol: str
    summary: str
    article_count: int = Field(ge=0)
    articles: list[NewsArticle] = Field(default_factory=list)


class StockNewsSymbolOutput(ApiModel):
    summary: str = Field(min_length=1)
    articles: list[NewsArticle] = Field(default_factory=list)


class StockNewsRequest(ApiModel):
    symbols: list[str] | None = None
    max_news_per_symbol: int = Field(default=5, ge=1, le=20)
    max_workers: int = Field(default=4, ge=1, le=4)


class StockNewsResponse(ApiModel):
    generated_at: datetime
    summaries: list[StockNewsSummary] = Field(default_factory=list)
    provider: str | None = None
    model: str | None = None


class ProviderHealth(ApiModel):
    provider: str
    model: str
    available: bool
    detail: str | None = None


class LlmHealthResponse(ApiModel):
    available: bool
    selected_provider: str | None = None
    selected_model: str | None = None
    providers: list[ProviderHealth] = Field(default_factory=list)
