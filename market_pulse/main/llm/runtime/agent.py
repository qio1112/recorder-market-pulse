"""Small tool loop. A session and its tool instances belong to one request."""

from dataclasses import dataclass
from time import monotonic

from pydantic import BaseModel, ValidationError

from .contracts import Tool
from .generation import Session, log


class EvidenceError(ValueError):
    """No verifiable answer within the configured limits."""


@dataclass
class Execution:
    name: str
    arguments: BaseModel
    result: BaseModel


class Agent:
    def __init__(self, session: Session, tools: list[Tool]):
        self.session = session
        self.tools = {tool.name: tool for tool in tools}
        if len(self.tools) != len(tools) or self.tools.keys() - set(session.settings.tools):
            raise ValueError("Duplicate or unauthorized tool")
        self.history: list[Execution] = []
        self.calls = 0

    async def _invoke(self, call: dict, available: list[Tool]) -> str:
        self.calls += 1
        if self.calls > self.session.settings.max_calls:
            raise ValueError("Tool budget exhausted")
        function = call["function"]
        tool = self.tools.get(function["name"])
        if tool not in available or sum(step.name == tool.name for step in self.history) >= tool.limit:
            return '{"error":"Tool unavailable or limit reached"}'
        try:
            args = tool.schema.model_validate_json(function["arguments"])
        except ValidationError:
            return '{"error":"Invalid tool arguments. Follow the supplied schema."}'
        started = monotonic()
        if self.session.context.emit:
            await self.session.context.emit({"type": "tool", "name": tool.name})
        output = await tool.execute(args)
        self.session.private |= tool.private
        self.history.append(Execution(tool.name, args, output))
        log.info(
            "%s tool=%s call=%s seconds=%.3f",
            self.session.context.trace,
            tool.name,
            self.calls,
            monotonic() - started,
        )
        return output.model_dump_json()

    async def run(
        self, messages: list[dict], *, required=(), validate=None, eligible=None, check_results=None
    ) -> str:
        settings = self.session.settings
        repairs = 0
        while True:
            available = [
                tool
                for tool in self.tools.values()
                if sum(s.name == tool.name for s in self.history) < tool.limit
            ]
            if eligible:
                available = [tool for tool in available if eligible(tool, self.history)]
            if self.calls >= settings.max_calls or self.session.turns + 1 >= settings.turns:
                available = []
            result = await self.session.turn(messages, tools=available)
            if result.calls:
                if not available or len(result.calls) > settings.max_calls - self.calls:
                    raise ValueError("Unexpected tool calls")
                messages.append(
                    {
                        "role": "assistant",
                        "content": result.content or None,
                        "tool_calls": result.calls,
                        **({"reasoning": result.reasoning} if result.reasoning else {}),
                    }
                )
                for call in result.calls:
                    content = await self._invoke(call, available)
                    messages.append({"role": "tool", "tool_call_id": call["id"], "content": content})
                if check_results:
                    check_results(self.history)
                continue
            reply = result.content.strip()
            missing = set(required) - {s.name for s in self.history}
            if reply and not missing and (validate is None or validate(reply, self.history)):
                return reply
            if repairs >= settings.repairs:
                raise EvidenceError("Missing tool evidence or invalid final answer")
            if self.session.context.emit:
                await self.session.context.emit({"type": "reset"})
            repairs += 1
            instruction = (
                "Use the required tools first: " + ", ".join(sorted(missing))
                if missing
                else "Answer using only source IDs and exact URLs from tool results."
            )
            messages.append({"role": "user", "content": instruction})
