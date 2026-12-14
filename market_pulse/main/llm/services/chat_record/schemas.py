from main.llm.schemas import ApiModel, ChatMessage
from main.llm.schemas import ChatRecordDraft as Output
from main.llm.schemas import ChatRecordRequest as Request

__all__ = ["ChatMessage", "Metadata", "Request", "Output"]


class Metadata(ApiModel):
    """Only these fields come from the model when saving an exchange verbatim."""

    title: str
    labels: list[str]
