"""Composition root for reusable services. Each run receives a fresh request context."""

import asyncio
import os
from time import monotonic

from main.data_source.instrument_profile import ProfileResolver

from .providers import load_provider_configs
from .runtime.client import OpenAIClient
from .runtime.contracts import Context, Service
from .runtime.generation import Runtime, log
from .runtime.routing import choose
from .runtime.usage import UsageStore
from .schemas import ModelRoute
from .services.chat import ChatService
from .services.chat_record import ChatRecordService
from .services.health import HealthService
from .services.record_labels import RecordLabelsService
from .services.stock_news import StockNewsService
from .tools.search_enrichment import SearchEnrichmentService
from .tools.url_reader import UrlReaderMcpClient
from .tools.web_search import SearxngMcpSearch


class Registry:
    def __init__(self, runtime: Runtime, services: list[Service]):
        self.runtime = runtime
        self.services = {service.config.key: service for service in services}
        if len(self.services) != len(services):
            raise ValueError("Duplicate service key")

    def selection(self, request):
        model = getattr(request, "model", None)
        route = (
            ModelRoute(primary=model, fallback="none") if model else getattr(request, "routing", None)
        )
        return choose(self.runtime.providers, route)

    async def run(self, key: str, request, auth=None, *, emit=None):
        service = self.services[key]
        context = Context(auth=auth, providers=self.selection(request), emit=emit)
        started = monotonic()
        try:
            async with asyncio.timeout(service.config.deadline):
                return await service.run(request, context)
        finally:
            log.info("%s service=%s seconds=%.3f", context.trace, key, monotonic() - started)

    async def close(self):
        await self.runtime.client.close()


def build_registry(records=None, *, runtime=None, web=None, resolver=None, reader=None):
    runtime = runtime or Runtime(OpenAIClient(), load_provider_configs(), UsageStore())
    web = web or SearxngMcpSearch()
    if reader is None and os.getenv("SEARXNG_ENRICHMENT_ENABLED", "").lower() in {"1", "true", "yes"}:
        reader = UrlReaderMcpClient()
    # The reader opens a scoped MCP connection only for eligible public hits.
    enrichment = SearchEnrichmentService(reader) if reader is not None else None
    return Registry(
        runtime,
        [
            ChatService(runtime, web, records, enrichment),
            RecordLabelsService(runtime),
            ChatRecordService(runtime),
            HealthService(runtime),
            StockNewsService(runtime, web, resolver or ProfileResolver(web), enrichment),
        ],
    )
