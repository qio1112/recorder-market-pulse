"""Shared construction and asynchronous invocation for LangChain agents."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any, TypeVar

from langchain.agents import create_agent
from langchain.agents.structured_output import ToolStrategy
from langchain_core.tools import BaseTool
from pydantic import BaseModel

from main.llm.providers import ProviderResult, ProviderRunner


OutputT = TypeVar("OutputT", bound=BaseModel)


class AgentFactory:
    def __init__(self, provider_runner: ProviderRunner | None = None):
        self.provider_runner = provider_runner or ProviderRunner()

    async def ainvoke(
        self,
        *,
        messages: list[dict[str, str]],
        system_prompt: str,
        response_model: type[OutputT],
        tools: Sequence[BaseTool] = (),
        max_tokens: int,
    ) -> ProviderResult:
        async def invoke_with_provider(_provider, model, _model_name):
            agent = create_agent(
                model=model,
                tools=list(tools),
                system_prompt=system_prompt,
                response_format=ToolStrategy(
                    response_model,
                    handle_errors=(
                        "The structured response is invalid. Correct it to match the "
                        "required schema, then submit it again."
                    ),
                ),
            )
            result = await agent.ainvoke({"messages": messages})
            structured = result.get("structured_response")
            if not isinstance(structured, response_model):
                structured = response_model.model_validate(structured)
            return {"output": structured, "messages": result.get("messages", [])}

        return await self.provider_runner.run(invoke_with_provider, max_tokens=max_tokens)


def last_tool_calls(agent_messages: list[Any], tool_name: str) -> list[dict[str, Any]]:
    calls: list[dict[str, Any]] = []
    for message in agent_messages:
        for call in getattr(message, "tool_calls", []) or []:
            if call.get("name") == tool_name:
                calls.append(call)
    return calls
