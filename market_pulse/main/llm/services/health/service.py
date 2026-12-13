import asyncio
from contextlib import nullcontext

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

    async def probe(self, provider: ProviderConfig, context: Context) -> ProviderHealth:
        detail = "not configured"
        if provider.enabled:
            session = self.runtime.session(self.config, context, provider)
            try:
                guard = self._local_lock if provider.resolve_local_model else nullcontext()
                # Reserve time for the next local model if the first is unresponsive.
                async with asyncio.timeout(self.config.deadline - 0.15), guard:
                    async with asyncio.timeout(
                        5.5 if provider.resolve_local_model else self.config.deadline
                    ):
                        await session.generate(HEALTH_PROMPT, PROBE_REQUEST, Probe)
                return ProviderHealth(provider=provider.name, model=session.model, available=True)
            except Exception as exc:
                detail = type(exc).__name__
        return ProviderHealth(
            provider=provider.name, model=provider.model, available=False, detail=detail
        )

    async def run(self, request: Request, context: Context) -> Output:
        providers = context.providers if request and request.model else self.runtime.providers
        statuses = await asyncio.gather(*(self.probe(p, context) for p in providers))
        first = next((p for p in statuses if p.available), None)
        return Output(
            available=first is not None,
            providers=statuses,
            selected_provider=first.provider if first else None,
            selected_model=first.model if first else None,
        )
