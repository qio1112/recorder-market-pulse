"""Only these data types cross the reader's MCP boundary."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class ReadRequest(Contract):
    url: str = Field(min_length=1, max_length=2048)


class PageText(Contract):
    status: Literal["ok"] = "ok"
    text: str = Field(min_length=1, max_length=1200, pattern=r"\S")
    media_type: Literal["text/html", "text/plain"]
    final_host: str = Field(min_length=1, max_length=253)
    truncated: bool
    title: str | None = Field(default=None, max_length=300)
    published_at: str | None = Field(default=None, max_length=40)


Reason = Literal[
    "invalid_url", "destination_denied", "redirect_denied", "unavailable",
    "rate_limited", "busy", "timeout", "too_large", "unsupported_type",
    "access_blocked", "unsafe_content", "empty_content",
]


class Rejection(Contract):
    status: Literal["error"] = "error"
    reason: Reason


OUTPUT_SCHEMA = {"type": "object", **TypeAdapter(PageText | Rejection).json_schema()}
