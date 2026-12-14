import sys
from pathlib import Path

import pytest

MARKET_PULSE_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MARKET_PULSE_ROOT))


@pytest.fixture
def runtime(monkeypatch):
    from copy import deepcopy

    from main.llm.providers import ProviderConfig
    from main.llm.runtime.generation import Runtime

    # Keep workflow tests offline. Yahoo-specific tests supply their own feed.
    monkeypatch.setattr("main.llm.services.stock_news.feeds.get_symbol_news", lambda *args, **kwargs: [])

    class FakeClient:
        def __init__(self):
            self.calls = []
            self.script = []

        async def complete(self, provider, model, messages, max_tokens, tools, schema):
            self.calls.append(dict(model=model, messages=deepcopy(messages), tools=tools, schema=schema))
            item = self.script.pop(0)
            if isinstance(item, Exception):
                raise item
            return item

        async def close(self):
            pass

    return Runtime(
        FakeClient(),
        [
            ProviderConfig(
                name=name,
                model=name,
                base_url="http://fixture.invalid",
                api_key="fixture",
                timeout_seconds=1,
                temperature=0.2,
            )
            for name in ("primary", "secondary")
        ],
    )
