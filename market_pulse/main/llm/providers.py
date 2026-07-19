"""Reusable LangChain model construction and ordered provider failover."""

from __future__ import annotations

import os
from typing import Awaitable, Callable, TypeVar
from urllib.parse import urlparse, urlunparse

import httpx
import yaml
from langchain_openai import ChatOpenAI
from openai import APIConnectionError, APITimeoutError, InternalServerError, RateLimitError
from pydantic import BaseModel, ConfigDict, Field

from main.utils.path_utils import get_resources_path


OPENAI_PLACEHOLDER_KEYS = {"", "replace-me", "replace-with-openai-api-key", "placeholder"}
T = TypeVar("T")


class NoLlmProviderAvailable(RuntimeError):
    pass


class ProviderConfig(BaseModel):
    model_config = ConfigDict(frozen=True)

    name: str
    model: str
    base_url: str
    api_key: str
    timeout_seconds: float = Field(gt=0)
    temperature: float
    resolve_local_model: bool = False

    @property
    def enabled(self) -> bool:
        return self.name != "openai" or self.api_key.strip().lower() not in OPENAI_PLACEHOLDER_KEYS


class ProviderResult(BaseModel):
    model_config = ConfigDict(frozen=True, arbitrary_types_allowed=True)

    value: object
    provider: str
    model: str


def _float_env(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, default))
    except (TypeError, ValueError):
        return default


def _docker_host_safe_base_url(base_url: str) -> str:
    """Make host LM Studio reachable from the Market Pulse Docker container."""
    if not os.path.exists("/.dockerenv"):
        return base_url
    if os.getenv("LLM_ALLOW_DOCKER_LOCALHOST", "").lower() in {"1", "true", "yes"}:
        return base_url
    parsed = urlparse(base_url)
    if parsed.hostname not in {"localhost", "127.0.0.1"}:
        return base_url
    netloc = "host.docker.internal"
    if parsed.port:
        netloc = f"{netloc}:{parsed.port}"
    return urlunparse(parsed._replace(netloc=netloc))


def _primary_file_config() -> dict[str, object]:
    """Load the existing LM Studio config as the primary provider source."""
    path = get_resources_path("config", "llm.yaml")
    if not os.path.exists(path):
        return {}
    with open(path, "r", encoding="utf-8") as config_file:
        raw = yaml.safe_load(config_file) or {}
    if not isinstance(raw, dict):
        raise ValueError(f"LLM config must be a mapping: {path}")
    return raw


def load_provider_configs() -> list[ProviderConfig]:
    primary = _primary_file_config()
    primary_api_key = os.getenv("LLM_API_KEY", "lm-studio") or "lm-studio"
    fallback_key_name = os.getenv("LLM_FALLBACK_API_KEY_ENV", "")
    fallback_api_key = (
        os.getenv(fallback_key_name, "") if fallback_key_name else os.getenv("LLM_FALLBACK_API_KEY", "")
    ) or "lm-studio"
    return [
        ProviderConfig(
            name=os.getenv("LLM_PROVIDER", str(primary.get("provider", "lmstudio"))),
            model=os.getenv("LLM_MODEL", str(primary.get("model", "local-model"))),
            base_url=_docker_host_safe_base_url(
                os.getenv("LLM_BASE_URL", str(primary.get("base_url", "http://localhost:1234/v1")))
            ),
            api_key=primary_api_key,
            timeout_seconds=_float_env(
                "LLM_TIMEOUT_SECONDS", float(primary.get("timeout_seconds", 60))
            ),
            temperature=_float_env("LLM_TEMPERATURE", float(primary.get("temperature", 0.2))),
            resolve_local_model=True,
        ),
        ProviderConfig(
            name="openai",
            model=os.getenv("OPENAI_LLM_MODEL", "gpt-5.4-mini"),
            base_url=os.getenv("OPENAI_LLM_BASE_URL", "https://api.openai.com/v1"),
            api_key=os.getenv("OPENAI_API_KEY", "replace-with-openai-api-key"),
            timeout_seconds=_float_env("OPENAI_LLM_TIMEOUT_SECONDS", 120),
            temperature=_float_env("OPENAI_LLM_TEMPERATURE", 0.2),
        ),
        ProviderConfig(
            name=os.getenv("LLM_FALLBACK_PROVIDER", "lmstudio-fallback"),
            model=os.getenv("LLM_FALLBACK_MODEL", "local-model"),
            base_url=_docker_host_safe_base_url(
                os.getenv("LLM_FALLBACK_BASE_URL", "http://localhost:1234/v1")
            ),
            api_key=fallback_api_key,
            timeout_seconds=_float_env("LLM_FALLBACK_TIMEOUT_SECONDS", 60),
            temperature=_float_env("LLM_FALLBACK_TEMPERATURE", 0.2),
            resolve_local_model=True,
        ),
    ]


async def _resolved_model(config: ProviderConfig) -> str:
    if not config.resolve_local_model or config.model != "local-model":
        return config.model
    headers = {"Authorization": f"Bearer {config.api_key}"} if config.api_key else {}
    async with httpx.AsyncClient(timeout=config.timeout_seconds) as client:
        response = await client.get(config.base_url.rstrip("/") + "/models", headers=headers)
        response.raise_for_status()
        models = response.json().get("data", [])
    if not models or not isinstance(models[0], dict) or not models[0].get("id"):
        raise NoLlmProviderAvailable(f"{config.name} returned no models")
    return str(models[0]["id"])


async def create_chat_model(config: ProviderConfig, *, max_tokens: int) -> tuple[ChatOpenAI, str]:
    model_name = await _resolved_model(config)
    model = ChatOpenAI(
        model=model_name,
        base_url=config.base_url,
        api_key=config.api_key,
        timeout=config.timeout_seconds,
        temperature=config.temperature,
        max_tokens=max_tokens,
        max_retries=0,
    )
    return model, model_name


def is_provider_unavailable(exc: Exception) -> bool:
    if isinstance(exc, NoLlmProviderAvailable):
        return True
    if isinstance(exc, (APIConnectionError, APITimeoutError, InternalServerError, RateLimitError)):
        return True
    if isinstance(exc, (httpx.ConnectError, httpx.ConnectTimeout, httpx.ReadTimeout)):
        return True
    response = getattr(exc, "response", None)
    status_code = getattr(exc, "status_code", None) or getattr(response, "status_code", None)
    return status_code == 429 or isinstance(status_code, int) and status_code >= 500


class ProviderRunner:
    """Runs one async operation through the configured provider order."""

    def __init__(self, providers: list[ProviderConfig] | None = None):
        self.providers = providers or load_provider_configs()

    async def run(
        self,
        operation: Callable[[ProviderConfig, ChatOpenAI, str], Awaitable[T]],
        *,
        max_tokens: int,
    ) -> ProviderResult:
        failures: list[str] = []
        for provider in self.providers:
            if not provider.enabled:
                failures.append(f"{provider.name}: disabled")
                continue
            try:
                model, model_name = await create_chat_model(provider, max_tokens=max_tokens)
                value = await operation(provider, model, model_name)
                return ProviderResult(value=value, provider=provider.name, model=model_name)
            except Exception as exc:
                if not is_provider_unavailable(exc):
                    raise
                failures.append(f"{provider.name}: unavailable")
        raise NoLlmProviderAvailable("No LLM provider is available (" + ", ".join(failures) + ")")
