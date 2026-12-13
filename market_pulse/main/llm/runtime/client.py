"""LM Studio Chat Completions and OpenAI Responses, with a shared turn contract."""

import json

from openai import APIStatusError, AsyncOpenAI, pydantic_function_tool

from .contracts import Turn


def schema_format(schema):
    definition = pydantic_function_tool(schema)["function"]
    for field in definition["parameters"].get("properties", {}).values():
        field.pop("default", None)
    return {"name": schema.__name__, "strict": True, "schema": definition["parameters"]}


def response_input(messages):
    items = []
    for m in messages:
        if m["role"] == "tool":
            items.append(
                dict(type="function_call_output", call_id=m["tool_call_id"], output=m["content"])
            )
            continue
        items.extend(m.get("reasoning", []))
        if m.get("content"):
            items.append({"role": m["role"], "content": m["content"]})
        for call in m.get("tool_calls", []):
            items.append(dict(type="function_call", call_id=call["id"], **call["function"]))
    return items


def read_usage(turn, usage, responses=False):
    if usage:
        turn.tokens = usage.total_tokens
        turn.inputs = usage.input_tokens if responses else usage.prompt_tokens
        turn.outputs = usage.output_tokens if responses else usage.completion_tokens
        details = usage.input_tokens_details if responses else usage.prompt_tokens_details
        turn.cached = getattr(details, "cached_tokens", 0) or 0
    return turn


class InvalidCompletion(ValueError):
    def __init__(self, reason, turn):
        super().__init__(reason)
        self.turn = turn


async def cloud(client, model, messages, max_tokens, tools, schema, emit, web_search_limit=0):
    options = dict(
        model=model,
        input=response_input(messages),
        max_output_tokens=max_tokens,
        reasoning={"effort": "none" if model == "gpt-6-luna" and not web_search_limit else "low"},
        store=False,
        include=["reasoning.encrypted_content"],
    )
    if web_search_limit:
        options.update(
            tools=[{"type": "web_search", "external_web_access": True}],
            tool_choice="required",
            max_tool_calls=web_search_limit,
            include=["web_search_call.action.sources"],
        )
    elif tools:
        options["tools"] = [dict(type="function", strict=False, **t["function"]) for t in tools]
    if schema:
        options["text"] = {"format": dict(type="json_schema", **schema_format(schema))}
    if emit:
        response = None
        async with await client.responses.create(**options, stream=True) as stream:
            async for event in stream:
                if event.type == "response.output_text.delta":
                    await emit({"type": "delta", "text": event.delta})
                elif event.type in {"response.completed", "response.incomplete", "response.failed"}:
                    response = event.response
    else:
        response = await client.responses.create(**options)
    if not response:
        raise ValueError("Interrupted OpenAI stream")
    turn = read_usage(Turn(""), response.usage, True)
    if web_search_limit:
        # Charge search actions even when the final generation was interrupted.
        calls = [item for item in response.output or [] if item.type == "web_search_call"]
        for call in calls:
            action = getattr(call, "action", None)
            if getattr(action, "type", None) == "search":
                turn.searches += 1
                turn.sources.update(s.url for s in action.sources or [] if s.type == "url")
        if not turn.searches or len(calls) > web_search_limit or any(
            call.status != "completed" for call in calls
        ):
            raise InvalidCompletion("Missing or unsuccessful web search", turn)
        for item in response.output:
            if item.type == "message":
                for part in item.content:
                    turn.sources.update(
                        a.url for a in getattr(part, "annotations", None) or [] if a.type == "url_citation"
                    )
    if response.status != "completed":
        raise InvalidCompletion("Incomplete OpenAI response", turn)
    turn.content = response.output_text
    for item in response.output:
        if item.type == "function_call":
            turn.calls.append(
                dict(
                    id=item.call_id,
                    type="function",
                    function=dict(name=item.name, arguments=item.arguments),
                )
            )
        elif item.type == "reasoning" and item.encrypted_content:
            turn.reasoning.append(item.model_dump(exclude_none=True))
        elif item.type == "message" and any(part.type == "refusal" for part in item.content):
            raise InvalidCompletion("Model refused the request", turn)
    return turn


class UnsupportedStream(Exception):
    pass


async def local_stream(client, options, emit):
    turn = Turn("")
    calls = {}
    finished = False
    try:
        stream = await client.chat.completions.create(
            **options, stream=True, stream_options={"include_usage": True}
        )
    except APIStatusError as exc:
        if exc.status_code in {400, 404, 405, 415, 422, 501}:
            raise UnsupportedStream from exc
        raise
    async with stream:
        async for chunk in stream:
            read_usage(turn, chunk.usage)
            if not chunk.choices:
                continue
            choice = chunk.choices[0]
            if choice.finish_reason in {"length", "content_filter"} or getattr(
                choice.delta, "refusal", None
            ):
                raise InvalidCompletion("Model refused or truncated its response", turn)
            if choice.finish_reason:
                finished = True
            if not choice.delta:
                continue
            if choice.delta.content:
                turn.content += choice.delta.content
                await emit({"type": "delta", "text": choice.delta.content})
            for part in choice.delta.tool_calls or []:
                call = calls.setdefault(
                    part.index, dict(id="", type="function", function=dict(name="", arguments=""))
                )
                if part.id:
                    call["id"] = part.id
                if part.function:
                    call["function"]["name"] += part.function.name or ""
                    call["function"]["arguments"] += part.function.arguments or ""
    if not turn.content and not calls:
        raise UnsupportedStream
    if not finished:
        raise ValueError("Interrupted stream")
    turn.calls = list(calls.values())
    return turn


class OpenAIClient:
    def __init__(self):
        self.clients = {}

    async def close(self):
        for client in self.clients.values():
            await client.close()
        self.clients.clear()

    async def complete(
        self, provider, model, messages, max_tokens, tools, schema, *, emit=None, web_search_limit=0
    ):
        if provider not in self.clients:
            self.clients[provider] = AsyncOpenAI(
                api_key=provider.api_key,
                base_url=provider.base_url,
                timeout=provider.timeout_seconds,
                max_retries=0,
            )
        client = self.clients[provider]
        if provider.name == "openai":
            return await cloud(client, model, messages, max_tokens, tools, schema, emit, web_search_limit)
        if web_search_limit:
            raise ValueError("Native search requires OpenAI")

        options = dict(model=model, max_tokens=max_tokens, temperature=provider.temperature)
        if tools:
            options["tools"] = tools
        if schema:
            if provider.structured_mode == "prompt":
                hint = "Return only JSON matching this schema: " + json.dumps(schema.model_json_schema())
                messages = [
                    dict(messages[0], content=messages[0]["content"] + "\n" + hint),
                    *messages[1:],
                ]
            else:
                options["response_format"] = {
                    "type": "json_schema",
                    "json_schema": schema_format(schema),
                }
        options["messages"] = messages
        if emit:
            return await local_stream(client, options, emit)
        response = await client.chat.completions.create(**options)
        choice = response.choices[0]
        message = choice.message
        if message.refusal or choice.finish_reason in {"length", "content_filter"}:
            raise InvalidCompletion(
                "Model refused or returned an incomplete response", read_usage(Turn(""), response.usage)
            )
        return read_usage(
            Turn(
                message.content or "",
                [
                    call.model_dump(include={"id", "function", "type"})
                    for call in message.tool_calls or []
                ],
            ),
            response.usage,
        )
