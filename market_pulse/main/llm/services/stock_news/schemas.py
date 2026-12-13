from main.llm.schemas import ApiModel
from main.llm.schemas import StockNewsRequest as Request
from main.llm.schemas import StockNewsResponse as Output


class Story(ApiModel):
    article_id: int
    summary: str


class EvidenceSummary(ApiModel):
    stories: list[Story]


__all__ = ["Request", "Output", "EvidenceSummary"]
