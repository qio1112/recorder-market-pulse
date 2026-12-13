"""Provider settings and failover classification."""

from __future__ import annotations

import os
from typing import Literal
from urllib.parse import urlparse, urlunparse

import httpx
import yaml
from openai import (
    APIConnectionError,
    APITimeoutError,
    InternalServerError,
    RateLimitError,
)
from pydantic import BaseModel, ConfigDict, Field

from main.utils.path_utils import get_resources_path

# Standard USD per million uncached input, cached input and output tokens.
OPENAI_RATES = {"gpt-6-luna": (0.10, 0.01, 0.50), "gpt-6.2-sol": (2.0, 0.10, 10.0)}
OPENAI_PLACEHOLDER_KEYS = {"", "replace-me", "replace-with-openai-api-key", "placeholder"}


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
    key: str = ""
    resolve_local_model: bool = False
    structured_mode: Literal["json_schema", "prompt"] = "json_schema"

    @property
    def enabled(self) -> bool:
        return self.name != "openai" or self.api_key.strip().lower() not in OPENAI_PLACEHOLDER_KEYS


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
            key="local",
            name=os.getenv("LLM_PROVIDER", str(primary.get("provider", "lmstudio"))),
            structured_mode=os.getenv("LLM_STRUCTURED_MODE", "json_schema"),
            model=os.getenv("LLM_MODEL", str(primary.get("model", "local-model"))),
            base_url=_docker_host_safe_base_url(
                os.getenv("LLM_BASE_URL", str(primary.get("base_url", "http://localhost:1234/v1")))
            ),
            api_key=primary_api_key,
            timeout_seconds=_float_env("LLM_TIMEOUT_SECONDS", float(primary.get("timeout_seconds", 60))),
            temperature=_float_env("LLM_TEMPERATURE", float(primary.get("temperature", 0.2))),
            resolve_local_model=True,
        ),
        *[
            ProviderConfig(
                key=model,
                name="openai",
                model=model,
                base_url=os.getenv("OPENAI_LLM_BASE_URL", "https://api.openai.com/v1"),
                api_key=os.getenv("OPENAI_API_KEY", "replace-with-openai-api-key"),
                timeout_seconds=_float_env("OPENAI_LLM_TIMEOUT_SECONDS", 120),
                temperature=0.2,
            )
            for model in OPENAI_RATES
        ],
        ProviderConfig(
            key="localBackup",
            name=os.getenv("LLM_FALLBACK_PROVIDER", "lmstudio-fallback"),
            structured_mode=os.getenv("LLM_FALLBACK_STRUCTURED_MODE", "json_schema"),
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


async def resolve_model(config: ProviderConfig) -> str:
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


def is_provider_unavailable(exc: Exception) -> bool:
    if isinstance(exc, NoLlmProviderAvailable):
        return True
    if isinstance(exc, (APIConnectionError, APITimeoutError, InternalServerError, RateLimitError)):
        return True
    if isinstance(exc, (httpx.ConnectError, httpx.ConnectTimeout, httpx.ReadTimeout)):
        return True
    response = getattr(exc, "response", None)
    status_code = getattr(exc, "status_code", None) or getattr(response, "status_code", None)
    if status_code == 404 or getattr(exc, "code", None) == "model_not_found":
        return True
    return status_code == 429 or isinstance(status_code, int) and status_code >= 500
