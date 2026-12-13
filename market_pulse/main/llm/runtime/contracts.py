"""Request-local execution contracts, independent of the HTTP layer."""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Awaitable, Callable, Literal, Protocol
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

from main.llm.providers import ProviderConfig
from main.llm.security import AuthContext


class Settings(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    key: str = Field(min_length=1)
    mode: Literal["structured", "agent", "probe", "pipeline"]
    deadline: float = Field(gt=0)
    attempt_timeout: float | None = Field(default=None, gt=0)
    local_timeout_floor: float = Field(default=0, ge=0)
    max_tokens: int = Field(gt=0)
    turns: int = Field(default=2, gt=0)
    repairs: int = Field(default=1, ge=0)
    tools: tuple[str, ...] = ()
    max_calls: int = Field(default=0, ge=0)
    token_budget: int = Field(default=64000, gt=0)
    input_chars: int = Field(default=100_000, gt=0)


@dataclass
class Context:
    auth: AuthContext | None = None
    providers: list[ProviderConfig] | None = None
    emit: Callable[[dict], Awaitable[None]] | None = None
    now: datetime = field(default_factory=lambda: datetime.now().astimezone())
    trace: str = field(default_factory=lambda: uuid4().hex[:12])
    news_budget_usd: float | None = None


class Service[In, Out](Protocol):
    config: Settings

    async def run(self, request: In, context: Context) -> Out: ...


@dataclass(frozen=True)
class Tool[In: BaseModel, Out: BaseModel]:
    name: str
    description: str
    schema: type[In]
    execute: Callable[[In], Awaitable[Out]]
    limit: int = 1
    private: bool = False

    def definition(self) -> dict:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.schema.model_json_schema(),
            },
        }


@dataclass
class Turn:
    content: str
    calls: list[dict] = field(default_factory=list)
    tokens: int | None = None
    inputs: int | None = None
    outputs: int | None = None
    cached: int = 0
    reasoning: list[dict] = field(default_factory=list)
    searches: int = 0
    sources: set[str] = field(default_factory=set)


class ModelClient(Protocol):
    async def complete(
        self,
        provider: ProviderConfig,
        model: str,
        messages: list[dict],
        max_tokens: int,
        tools: list[dict],
        schema: type[BaseModel] | None,
        *,
        emit: Callable[[dict], Awaitable[None]] | None = None,
        web_search_limit: int = 0,
    ) -> Turn: ...

    async def close(self) -> None: ...
