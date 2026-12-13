from typing import Literal

from main.llm.schemas import ApiModel
from main.llm.schemas import StockNewsRequest as Request
from main.llm.schemas import StockNewsResponse as Output


class Story(ApiModel):
    article_id: int
    summary: str


class EvidenceSummary(ApiModel):
    stories: list[Story]


class WebStory(ApiModel):
    title: str
    publisher: str
    link: str
    publish_time: str
    summary: str


class WebReport(ApiModel):
    status: Literal["ok", "no_news", "unavailable"]
    stories: list[WebStory]


__all__ = ["Request", "Output", "EvidenceSummary", "WebReport"]
