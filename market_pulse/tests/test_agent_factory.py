import asyncio

from main.llm.agent_factory import AgentFactory
from main.llm.providers import ProviderResult
from main.llm.schemas import ChatAgentOutput


class FakeProviderRunner:
    async def run(self, operation, *, max_tokens):
        value = await operation(object(), object(), "fake-model")
        return ProviderResult(value=value, provider="fake", model="fake-model")


def test_agent_factory_uses_create_agent_and_ainvoke(monkeypatch):
    captured = {}

    class FakeAgent:
        async def ainvoke(self, state):
            captured["state"] = state
            return {
                "structured_response": ChatAgentOutput(reply="done"),
                "messages": ["trace"],
            }

    def fake_create_agent(**kwargs):
        captured["create"] = kwargs
        return FakeAgent()

    monkeypatch.setattr("main.llm.agent_factory.create_agent", fake_create_agent)
    factory = AgentFactory(FakeProviderRunner())

    result = asyncio.run(factory.ainvoke(
        messages=[{"role": "user", "content": "hello"}],
        system_prompt="system",
        response_model=ChatAgentOutput,
        max_tokens=100,
    ))

    assert captured["create"]["system_prompt"] == "system"
    assert "Correct it to match" in captured["create"]["response_format"].handle_errors
    assert captured["state"]["messages"][0]["content"] == "hello"
    assert result.value["output"].reply == "done"
