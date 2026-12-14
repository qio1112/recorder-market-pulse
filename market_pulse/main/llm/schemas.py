"""Pydantic contracts shared by Market Pulse LLM agents and APIs."""

from __future__ import annotations

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from main.data_source.news_inputs import news_rows


class ApiModel(BaseModel):
    model_config = ConfigDict(populate_by_name=True, extra="forbid")


class ChatMessage(ApiModel):
    role: Literal["system", "user", "assistant"]
    content: str = Field(min_length=1)


class ModelRoute(ApiModel):
    primary: str = "local"
    fallback: str = "auto"


class RoutedRequest(ApiModel):
    routing: ModelRoute | None = None


class ChatRequest(ApiModel):
    model: str | None = None
    messages: list[ChatMessage] = Field(min_length=1)
    chat_mode: str | None = Field(default=None, alias="chatMode")
    include_related_records: bool = Field(default=False, alias="includeRelatedRecords")


class ChatResponse(ApiModel):
    reply: str
    record_ids: list[str] = Field(default_factory=list, alias="recordIds")
    tool_usages: list[str] = Field(default_factory=list, alias="toolUsages")
    provider: str | None = None
    model: str | None = None


class RecordLabelsRequest(RoutedRequest):
    title: str = ""
    content: str = ""
    max_labels: int = Field(default=8, ge=1, le=12, alias="maxLabels")


class RecordLabelsOutput(ApiModel):
    labels: list[str] = Field(default_factory=list, max_length=12)


class ChatRecordRequest(RoutedRequest):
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
    # Internal search metadata. Do not send it to the summary model or chat.
    engines: list[str] = Field(default_factory=list, exclude=True)


class SummarizedArticle(NewsArticle):
    news_summary: str
    search_sources: list[str]


class StockNewsSummary(ApiModel):
    symbol: str
    summary: str
    instrument_resolved: bool = True
    rate_limited: bool = False
    article_count: int = Field(ge=0)
    articles: list[SummarizedArticle] = Field(default_factory=list)
    searched_with: list[str] = Field(default_factory=list)
    unavailable_searches: list[str] = Field(default_factory=list)


class NewsRoute(ModelRoute):
    fallback: str = "none"
    search_provider: Literal["searxng", "combined"] = Field(default="searxng", alias="searchProvider")
    supplemental_model: Literal["gpt-6-luna", "gpt-6.2-sol"] | None = Field(
        default=None, alias="supplementalModel"
    )
    monthly_budget_usd: float = Field(default=10, ge=0, le=999999.99, multiple_of=0.01, alias="monthlyBudgetUsd")

    @model_validator(mode="before")
    @classmethod
    def news_defaults(cls, data):
        if not isinstance(data, dict):
            return data
        # A retry may restore a model-only route from before search was configurable.
        if "primary" in data and not {"searchProvider", "search_provider"} & data.keys():
            return {"searchProvider": "searxng", "fallback": "auto", **data}
        if data.get("searchProvider", data.get("search_provider")) == "combined":
            if not {"supplementalModel", "supplemental_model"} & data.keys():
                return {"supplementalModel": "gpt-6-luna", **data}
        return data

    @model_validator(mode="after")
    def validate_search(self):
        if (self.search_provider == "combined") != (self.supplemental_model is not None):
            raise ValueError("Only combined news search uses a supplemental model")
        return self


class StockNewsRequest(RoutedRequest):
    routing: NewsRoute = Field(default_factory=NewsRoute)
    symbols: list[str] | None = None
    reporting_date: date | None = None
    max_news_per_symbol: int = Field(default=5, ge=1, le=20)
    max_workers: int = Field(default=4, ge=1, le=4)

    @field_validator("symbols")
    @classmethod
    def normalize_inputs(cls, rows):
        return news_rows(rows) if rows else rows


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
    latency_ms: int | None = None


class LlmHealthResponse(ApiModel):
    available: bool
    selected_provider: str | None = None
    selected_model: str | None = None
    providers: list[ProviderHealth] = Field(default_factory=list)
