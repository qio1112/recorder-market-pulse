import asyncio
from contextlib import nullcontext
from time import monotonic

from main.llm.providers import ProviderConfig
from main.llm.runtime.contracts import Context
from main.llm.runtime.generation import Runtime
from main.llm.schemas import ProviderHealth

from .config import CONFIG
from .prompts import HEALTH_PROMPT, PROBE_REQUEST
from .schemas import Output, Probe, Request


class HealthService:
    config = CONFIG

    def __init__(self, runtime: Runtime):
        self.runtime = runtime
        # Local endpoints can refer to different models on a single host.
        self._local_lock = asyncio.Lock()
        self._draining: set[asyncio.Task] = set()

    async def probe(self, provider: ProviderConfig, context: Context) -> ProviderHealth:
        started = monotonic()
        detail = "not configured"
        model = provider.model
        if provider.enabled:
            try:
                session = self.runtime.session(self.config, context, provider)
                guard = self._local_lock if provider.resolve_local_model else nullcontext()
                limit = (
                    self.config.local_timeout
                    if provider.resolve_local_model
                    else self.config.cloud_timeout
                )
                # The backup gets its full allowance once the first local model releases the lock.
                async with guard, asyncio.timeout(limit):
                    await session.generate(HEALTH_PROMPT, PROBE_REQUEST, Probe)
                model = session.model or provider.model
                detail = None
            except Exception as exc:
                detail = type(exc).__name__
        return ProviderHealth(
            provider=provider.name,
            model=model,
            available=detail is None,
            detail=detail,
            latency_ms=round((monotonic() - started) * 1000),
        )

    async def run(self, request: Request, context: Context) -> Output:
        providers = context.providers if request and request.model else self.runtime.providers
        started = monotonic()
        tasks = [asyncio.create_task(self.probe(p, context)) for p in providers]
        try:
            if tasks:
                await asyncio.wait(tasks, timeout=self.config.collection_timeout)
            statuses = [
                task.result()
                if task.done() and not task.cancelled()
                else ProviderHealth(
                    provider=p.name,
                    model=p.model,
                    available=False,
                    detail="TimeoutError",
                    latency_ms=round((monotonic() - started) * 1000),
                )
                for p, task in zip(providers, tasks)
            ]
        finally:
            # HTTP cancellation and usage logging can outlast the response budget.
            # Keep cleanup tasks alive without holding back completed results.
            for task in tasks:
                if not task.done():
                    self._draining.add(task)
                    task.add_done_callback(self._draining.discard)
                    task.cancel()
        first = next((p for p in statuses if p.available), None)
        return Output(
            available=first is not None,
            providers=statuses,
            selected_provider=first.provider if first else None,
            selected_model=first.model if first else None,
        )
