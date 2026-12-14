"""A bounded conversation with provider selection isolated to each model turn."""

import asyncio
import json
import logging
from time import monotonic
from typing import Callable

from pydantic import BaseModel

from main.llm.providers import (
    NoLlmProviderAvailable,
    ProviderConfig,
    is_provider_unavailable,
    resolve_model,
)
from main.utils.rate_limit import is_rate_limited

from .client import InvalidCompletion, UnsupportedStream
from .contracts import Context, ModelClient, Settings, Turn

log = logging.getLogger("uvicorn.error")


class Session:
    def __init__(
        self,
        runtime: "Runtime",
        settings: Settings,
        context: Context,
        provider: ProviderConfig | None = None,
    ):
        self.settings = settings
        self.context = context
        self.client = runtime.client
        self.providers = [provider] if provider else (context.providers or runtime.providers)
        self.usage = runtime.usage
        self.stream = bool(context.emit)
        self.index = self.turns = self.tokens = 0
        self.provider = self.model = None
        self.private = False
        self.rate_limited = False

    async def turn(self, messages: list[dict], *, tools=(), schema=None, web_search_limit=0) -> Turn:
        if len(json.dumps(messages, ensure_ascii=False)) > self.settings.input_chars:
            raise ValueError("Model input exceeds service limit")
        if self.turns >= self.settings.turns:
            raise ValueError("Model turn limit reached")
        remaining = self.settings.token_budget - self.tokens
        if remaining <= 0:
            raise ValueError("Session token budget exhausted")
        self.turns += 1
        while self.index < len(self.providers):
            config = self.providers[self.index]
            if not config.enabled:
                self.index += 1
                continue
            if config.resolve_local_model and config.timeout_seconds < self.settings.local_timeout_floor:
                config = config.model_copy(update={"timeout_seconds": self.settings.local_timeout_floor})
            start = monotonic()
            model, result, status = config.model, None, "error"
            max_tokens = min(self.settings.max_tokens, remaining)
            reservation = None
            rejected = False
            if config.name == "openai" and self.context.news_budget_usd is not None:
                if self.usage is None:
                    raise RuntimeError("News usage tracking is required")
                reservation = await asyncio.to_thread(
                    self.usage.reserve_news, self.context.news_budget_usd, self.providers[0].model,
                    model, config.key != self.providers[0].key, max_tokens, web_search_limit,
                )
            attempt = asyncio.timeout(self.settings.attempt_timeout)
            try:
                # Discovery and generation share a wall-clock limit even if the SDK
                # starts a fresh read timeout for each operation.
                async with attempt:
                    model = self.model or await resolve_model(config)
                    args = (
                        config,
                        model,
                        messages,
                        max_tokens,
                        [tool.definition() for tool in tools],
                        schema,
                    )
                    if web_search_limit:
                        result = await self.client.complete(*args, web_search_limit=web_search_limit)
                    elif self.stream:
                        try:
                            result = await self.client.complete(*args, emit=self.context.emit)
                        except UnsupportedStream:
                            self.stream = False
                            await self.context.emit({"type": "buffered"})
                    if result is None:
                        result = await self.client.complete(*args)
                status = "ok"
            except InvalidCompletion as exc:
                result = exc.turn
                raise
            except asyncio.CancelledError:
                status = "cancelled"
                raise
            except Exception as exc:
                rejected = getattr(exc, "status_code", None) in {400, 401, 403, 404, 422, 429}
                self.rate_limited |= is_rate_limited(exc)
                if not attempt.expired() and not is_provider_unavailable(exc):
                    raise
                log.warning(
                    "%s %s unavailable provider=%s reason=%s",
                    self.context.trace,
                    self.settings.key,
                    config.name,
                    type(exc).__name__,
                )
                # Never forward retrieved private context to a different provider.
                if self.private:
                    raise NoLlmProviderAvailable("Private model session interrupted") from exc
                self.index += 1
                self.model = None
                if self.context.emit:
                    await self.context.emit({"type": "reset"})
                continue
            finally:
                if self.usage:
                    try:
                        await asyncio.to_thread(
                            self.usage.record,
                            self.settings.key,
                            self.providers[0].model,
                            config.name,
                            model,
                            status,
                            config.key != self.providers[0].key,
                            monotonic() - start,
                            result,
                            reservation,
                            rejected,
                        )
                    except Exception:
                        log.exception("Unable to record model usage")
            self.tokens += result.tokens if result.tokens is not None else self.settings.max_tokens
            self.provider, self.model = config.name, model
            log.info(
                "%s %s turn=%s provider=%s model=%s seconds=%.3f tokens=%s",
                self.context.trace,
                self.settings.key,
                self.turns,
                config.name,
                model,
                monotonic() - start,
                result.tokens,
            )
            return result
        raise NoLlmProviderAvailable("No available model provider")

    async def generate[T: BaseModel](
        self, prompt: str, content: str, schema: type[T], check: Callable[[T], T] | None = None
    ) -> T:
        messages = [{"role": "system", "content": prompt}, {"role": "user", "content": content}]
        for attempt in range(self.settings.repairs + 1):
            result = await self.turn(messages, schema=schema)
            try:
                output = schema.model_validate_json(result.content)
                return check(output) if check else output
            except ValueError:
                if attempt == self.settings.repairs:
                    raise ValueError("Invalid structured output") from None
                log.info("%s %s correction=%s", self.context.trace, self.settings.key, attempt + 1)
                messages.append(
                    {
                        "role": "user",
                        "content": "Regenerate valid JSON. Follow the schema and all source and formatting constraints.",
                    }
                )


class Runtime:
    def __init__(self, client: ModelClient, providers: list[ProviderConfig], usage=None):
        self.usage = usage
        self.client = client
        self.providers = providers

    def session(self, settings: Settings, context: Context, provider=None) -> Session:
        return Session(self, settings, context, provider)
