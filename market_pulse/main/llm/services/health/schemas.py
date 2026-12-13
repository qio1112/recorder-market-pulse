from typing import Literal

from main.llm.schemas import ApiModel
from main.llm.schemas import LlmHealthResponse as Output


class Request(ApiModel):
    model: str | None = None


class Probe(ApiModel):
    reply: Literal["OK"]


__all__ = ["Request", "Output", "Probe"]
