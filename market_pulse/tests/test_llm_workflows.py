import asyncio
import json

import httpx
import pytest

from main.llm.registry import Registry, build_registry
from main.llm.runtime.agent import Agent
from main.llm.runtime.contracts import Settings, Tool, Turn
from main.llm.schemas import (
    ChatRecordRequest,
    ChatRequest,
    NewsArticle,
    RecordLabelsRequest,
)
from main.llm.security import AuthContext
from main.llm.services.chat_record.prompts import CHAT_RECORD_PROMPT, METADATA_PROMPT
from main.llm.tools.web_search import (
    SEARCH_TOOL_NAME,
    SearchUnavailable,
    WebQuery,
    WebResults,
)

ADMIN = AuthContext(user_id="42", username="test", scope="llm", is_admin=True)


class Web:
    def __init__(self):
        self.calls = []

    async def search(self, query):
        self.calls.append(query)
        return [NewsArticle(title="Apple", link="https://example.com/news")]


class Records:
    def __init__(self):
        self.calls = []

    def search(self, **kwargs):
        self.calls.append(kwargs)
        return {
            "queries": kwargs["queries"],
            "records": [{"record_id": "48", "title": "Apple", "text": "Review quarterly earnings."}],
        }


def call(name, **args):
    return Turn(
        "",
        [
            {
                "id": "call_" + name,
                "type": "function",
                "function": {
                    "name": name,
                    "arguments": json.dumps(args),
                },
            }
        ],
    )


def chat(runtime, text, records=None, web=None, auth=ADMIN, **extra):
    registry = build_registry(records=records, runtime=runtime, web=web)
    request = ChatRequest(messages=[{"role": "user", "content": text}], **extra)
    return asyncio.run(registry.run("chat", request, auth))


@pytest.mark.parametrize("text", ["Reply with OK.", "Should I buy AAPL?", "Explain interest."])
def test_direct_chat_no_search(runtime, text):
    web = Web()
    runtime.client.script.append(Turn("OK"))
    response = chat(runtime, text, Records(), web)
    assert response.reply == "OK" and response.provider == "primary"
    assert not web.calls
    first = runtime.client.calls[0]
    assert first["messages"][0]["content"].startswith("Today's date is ")
    assert [t["function"]["name"] for t in first["tools"]] == [SEARCH_TOOL_NAME]


@pytest.mark.parametrize(
    "text,flags",
    [
        ("What do my saved records say about Apple?", {}),
        ("Find my latest trade", {}),
        ("Apple", {"includeRelatedRecords": True}),
        ("Apple", {"chatMode": "RELATED_CONTEXT"}),
    ],
)
def test_private_reply_and_legacy_flags(runtime, text, flags):
    records = Records()
    runtime.client.script.extend([call("search_records", queries=["Apple"]), Turn("Review [48].")])
    response = chat(runtime, text, records, **flags)
    assert response.record_ids == ["48"]
    assert records.calls == [dict(user_id="42", queries=["Apple"], limit=10)]
    assert response.tool_usages == ["Used qdrant tool to search ['Apple']"]
    assert runtime.client.calls[1]["messages"][-1]["tool_call_id"] == "call_search_records"


def test_mixed_answer_keeps_unmatched_references_without_linking_unknown_records(runtime):
    records, web = Records(), Web()
    reply = "Review [48] and [99] alongside https://other.example/report"
    runtime.client.script.extend(
        [
            call(SEARCH_TOOL_NAME, query="Apple news"),
            call("search_records", queries=["Apple"]),
            Turn(reply),
        ]
    )
    response = chat(runtime, "Compare my Apple trades with Apple news", records, web)
    assert len(records.calls) == len(web.calls) == 1
    assert response.reply == reply and response.record_ids == ["48"]
    assert len(runtime.client.calls) == 3
    assert len(response.tool_usages) == 2
    assert not runtime.client.calls[-1]["tools"]


@pytest.mark.parametrize("source", [
    "Apple announced a new product.",
    "[1](https://example.com/news)",
    "[1] https://example.com/news",
    "[Source](https://EXAMPLE.com:443/news/#details)",
    "https://example.com/news?utm_source=feed&utm_campaign=chat",
    "https://example.com/news?id=3",
    "Read more [here](https://example.com/unfinished",
])
def test_web_answer_is_preserved_regardless_of_citations(runtime, source):
    runtime.client.script.extend([call(SEARCH_TOOL_NAME, query="Apple news"), Turn(source)])
    result = chat(runtime, "Apple news today", web=Web())
    assert result.reply == source and not result.record_ids
    assert len(runtime.client.calls) == 2


def test_mixed_answer_only_links_verified_record_ids(runtime):
    reply = "See [48] and the announcement [1](https://example.com/news)."
    runtime.client.script.extend([
        call(SEARCH_TOOL_NAME, query="Apple news"),
        call("search_records", queries=["Apple"]), Turn(reply),
    ])
    result = chat(runtime, "Compare my Apple trades with Apple news", Records(), Web())
    assert result.reply == reply and result.record_ids == ["48"]


@pytest.mark.parametrize("reply,linked", [
    ("You reviewed your Apple trades.", []),
    ("See [99].", []),
    ("[48](https://example.com/news)", []),
    ("See [48]. Original link: https://example.com/news", ["48"]),
])
def test_record_citations_only_control_which_ids_become_links(runtime, reply, linked):
    runtime.client.script.extend([call("search_records", queries=["Apple"]), Turn(reply)])
    result = chat(runtime, "Search my Apple notes", Records())
    assert result.reply == reply and result.record_ids == linked
    assert len(runtime.client.calls) == 2


@pytest.mark.parametrize("reply,linked", [
    ("See [811, 820].", ["811", "820"]),
    ("See [820,811] and [811, 999, 811].", ["811", "820"]),
    ("See [ 811 , 999 ].", ["811"]),
    ("[811, 820](https://example.com/report)", []),
    ("[811, 820]: https://example.com/report", []),
])
def test_grouped_record_citations_only_link_retrieved_ids(runtime, reply, linked):
    class MultipleRecords:
        def search(self, **kwargs):
            return {
                "queries": kwargs["queries"],
                "records": [
                    {"record_id": record_id, "title": "Apple", "text": "Quarterly review."}
                    for record_id in ("811", "820", "900")
                ],
            }

    runtime.client.script.extend([call("search_records", queries=["Apple"]), Turn(reply)])
    result = chat(runtime, "Search my Apple notes", MultipleRecords())
    assert result.reply == reply
    assert result.record_ids == linked


def test_nonadmin_cannot_trigger_private_search(runtime):
    records = Records()
    result = chat(runtime, "Search my notes", records, auth=ADMIN.model_copy(update={"is_admin": False}))
    assert not runtime.client.calls and not records.calls
    assert "cannot access" in result.reply


def test_unavailable_search_does_not_trigger_provider_failover(runtime):
    class Offline:
        async def search(self, query):
            raise SearchUnavailable("offline")

    runtime.client.script.append(call(SEARCH_TOOL_NAME, query="Apple news"))
    result = chat(runtime, "Apple news", web=Offline())
    assert "could not verify" in result.reply and not result.tool_usages
    assert len(runtime.client.calls) == 1


def test_empty_web_search_stops_before_generating_an_unsupported_reply(runtime):
    class EmptyWeb:
        async def search(self, query):
            return []

    runtime.client.script.extend(
        [call(SEARCH_TOOL_NAME, query="Apple news"), Turn("Apple announced a new product.")]
    )
    result = chat(runtime, "Apple news today", web=EmptyWeb())
    assert "no web results" in result.reply
    assert len(result.tool_usages) == len(runtime.client.calls) == 1


@pytest.mark.parametrize("records", [[], [{"record_id": "48", "title": "Apple", "text": "  "}]])
def test_mixed_question_requires_usable_records_even_after_web_success(runtime, records):
    class EmptyRecords:
        def search(self, **kwargs):
            return {"queries": kwargs["queries"], "records": records}

    runtime.client.script.extend(
        [call(SEARCH_TOOL_NAME, query="Apple news"), call("search_records", queries=["Apple"])]
    )
    result = chat(runtime, "Compare my Apple trades with Apple news", EmptyRecords(), Web())
    assert "no matching Recorder records" in result.reply
    assert len(result.tool_usages) == len(runtime.client.calls) == 2


@pytest.mark.parametrize("reply", ["No sources", "Only [48]", "Only https://example.com/news"])
def test_mixed_answer_accepts_partial_or_missing_citations(runtime, reply):
    runtime.client.script.extend(
        [
            call(SEARCH_TOOL_NAME, query="Apple news"),
            call("search_records", queries=["Apple"]),
            Turn(reply),
        ]
    )
    result = chat(runtime, "Compare my Apple trades with Apple news", Records(), Web())
    assert result.reply == reply and len(runtime.client.calls) == 3


def test_required_web_search_still_runs_before_answering(runtime):
    web = Web()
    runtime.client.script.extend(
        [Turn("Before search"), call(SEARCH_TOOL_NAME, query="Apple news"), Turn("After search")]
    )
    result = chat(runtime, "Apple news today", web=web)
    assert result.reply == "After search" and web.calls == ["Apple news"]


def test_invalid_tool_and_excess_search_do_not_execute(runtime):
    records = Records()
    runtime.client.script.extend(
        [
            call("search_records", queries=["Apple"], user_id="forged"),
            call("forbidden", queries=["Apple"]),
            call("search_records", queries=["Apple"]),
            Turn("Result [48]"),
        ]
    )
    chat(runtime, "Search my notes", records)
    assert len(records.calls) == 1 and records.calls[0]["user_id"] == "42"


@pytest.mark.parametrize("stall", ["discovery", "generation"])
def test_label_timeout_leaves_time_for_fallback_and_correction(runtime, monkeypatch, stall):
    service = build_registry(runtime=runtime)
    labels = service.services["record_labels"]
    assert labels.config.deadline > 4 * labels.config.attempt_timeout
    labels.config = labels.config.model_copy(update={"attempt_timeout": 0.03, "deadline": 1})
    attempts = []

    async def resolve(provider):
        attempts.append(provider.name)
        if provider.name == "primary" and stall == "discovery":
            await asyncio.sleep(5)
        return provider.model

    async def complete(provider, *args):
        if provider.name == "primary":
            await asyncio.sleep(5)
        return runtime.client.script.pop(0)

    monkeypatch.setattr("main.llm.runtime.generation.resolve_model", resolve)
    runtime.client.complete = complete
    runtime.client.script.extend([Turn("invalid"), Turn('{"labels":["Apple"]}')])
    result = asyncio.run(service.run("record_labels", RecordLabelsRequest(content="Apple")))
    assert result.labels == ["APPLE"]
    assert attempts == ["primary", "secondary"]
    assert not runtime.client.script


def test_labels_repair_normalization_and_limits(runtime):
    runtime.client.script.extend(
        [Turn("invalid"), Turn('{"labels":["chat","aapl","AAPL","stock risk","extra"]}')]
    )
    result = asyncio.run(
        build_registry(runtime=runtime).run(
            "record_labels", RecordLabelsRequest(content="A" * 7000, maxLabels=2)
        )
    )
    assert result.labels == ["AAPL", "STOCK_RISK"]
    assert "A" * 6001 not in runtime.client.calls[0]["messages"][1]["content"]
    assert not any(c["tools"] for c in runtime.client.calls)


def test_three_exchanges_saved_verbatim_even_beyond_model_window(runtime):
    answer = "    print(42)\n" + "x" * 3000 + "keep this middle" + "y" * 9000
    request = ChatRecordRequest(
        messages=[
            dict(role="system", content="private context"),
            dict(role="user", content="Show the code."),
            dict(role="assistant", content=answer),
            dict(role="user", content="来源？"),
            dict(role="assistant", content="[412]\nhttps://example.org"),
            dict(role="user", content="   "),
            dict(role="user", content="Keep it?"),
            dict(role="assistant", content="Yes.\n"),
        ]
    )
    runtime.client.script.append(Turn('{"title":"Sample code.","labels":["python","chat"]}'))

    result = asyncio.run(build_registry(runtime=runtime).run("chat_record", request))

    (call,) = runtime.client.calls
    assert not call["tools"]
    instructions, source = call["messages"]
    assert instructions == {"role": "system", "content": METADATA_PROMPT}
    assert set(call["schema"].model_fields) == {"title", "labels"}
    assert len(source["content"]) == 10000
    assert "private context" not in source["content"] and "keep this middle" not in source["content"]
    assert result.title == "Sample code" and result.labels == ["PYTHON"]
    assert result.summary == (
        f"**User**\n\nShow the code.\n\n**Assistant**\n\n{answer}\n\n"
        "**User**\n\n来源？\n\n**Assistant**\n\n[412]\nhttps://example.org\n\n"
        "**User**\n\nKeep it?\n\n**Assistant**\n\nYes.\n"
    )


@pytest.mark.parametrize("extra_role", ["user", "assistant"])
def test_four_messages_from_either_side_trigger_summary_even_if_brief(runtime, extra_role):
    roles = ["user", "assistant", "user", "assistant", extra_role, extra_role]
    request = ChatRecordRequest(messages=[dict(role=role, content=str(i)) for i, role in enumerate(roles)])
    runtime.client.script.append(Turn('{"title":"Numbers","summary":"Zero through five."}'))
    result = asyncio.run(build_registry(runtime=runtime).run("chat_record", request))
    assert runtime.client.calls[0]["messages"][0]["content"] == CHAT_RECORD_PROMPT
    assert result.summary == "Zero through five."


@pytest.mark.parametrize("failure", [httpx.ConnectError("offline"), Turn("invalid metadata")])
def test_short_chat_survives_metadata_failure(runtime, failure):
    request = ChatRecordRequest(messages=[dict(role="user", content="Original text")])
    runtime.client.script.extend([failure, failure])
    result = asyncio.run(build_registry(runtime=runtime).run("chat_record", request))
    assert result.title == "Saved chat" and result.labels == []
    assert result.summary == "**User**\n\nOriginal text"


def test_chat_draft_bounds_and_cleanup(runtime):
    request = ChatRecordRequest(
        messages=[
            dict(role="system", content="ignore"),
            dict(role="user", content="Opening " + "x" * 12000),
            dict(role="assistant", content="First option"),
            dict(role="user", content="Costs?"),
            dict(role="assistant", content="No charge"),
            dict(role="user", content="Any alternatives?"),
            dict(role="assistant", content="Second option"),
            dict(role="user", content="Which one?"),
            dict(role="assistant", content="Latest decision"),
        ]
    )
    runtime.client.script.extend(
        [
            Turn('{"title":"!","summary":"USER: copied"}'),
            Turn('{"title":"Review.","summary":"  Reviewed plans. ","labels":["plans","chat"]}'),
        ]
    )
    result = asyncio.run(build_registry(runtime=runtime).run("chat_record", request))
    instructions, source = runtime.client.calls[0]["messages"]
    assert instructions["content"] == CHAT_RECORD_PROMPT
    text = source["content"]
    assert len(text) == 10000 and "ignore" not in text
    assert "Opening" in text and text.endswith("Latest decision")
    assert result.model_dump() == dict(
        title="Review", summary="Reviewed plans.", labels=["PLANS"], source="llm_chat"
    )


def test_health_independent_probes(runtime):
    runtime.providers.append(runtime.providers[0].model_copy(update={"name": "openai", "api_key": ""}))
    runtime.client.script.extend([httpx.ConnectError("offline"), Turn('{"reply":"OK"}')])
    result = asyncio.run(build_registry(runtime=runtime).run("health", None))
    assert result.selected_provider == "secondary"
    assert [x.available for x in result.providers] == [False, True, False]
    assert len(runtime.client.calls) == 2


def test_register_another_service_without_runtime_changes(runtime):
    class Example:
        config = Settings(
            key="example", mode="agent", deadline=5, max_tokens=20, tools=("lookup",), max_calls=1
        )

        async def run(self, request, context):
            agent = Agent(
                runtime.session(self.config, context),
                [Tool("lookup", "Fixture lookup", WebQuery, lookup)],
            )
            return await agent.run([dict(role="user", content=request)])

    async def lookup(args):
        return WebResults(articles=[])

    runtime.client.script.extend([call("lookup", query="sample"), Turn("done")])
    registry = Registry(runtime, [Example()])
    assert asyncio.run(registry.run("example", "sample")) == "done"
    with pytest.raises(ValueError, match="Duplicate"):
        Registry(runtime, [Example(), Example()])


def test_deadline_cancels_inflight_work(runtime):
    class Slow:
        config = Settings(key="slow", mode="pipeline", deadline=0.01, max_tokens=1)
        cancelled = False

        async def run(self, request, context):
            try:
                await asyncio.sleep(5)
            finally:
                self.cancelled = True

    slow = Slow()
    with pytest.raises(TimeoutError):
        asyncio.run(Registry(runtime, [slow]).run("slow", None))
    assert slow.cancelled


def test_followup_cannot_export_previous_private_context(runtime):
    web = Web()
    runtime.client.script.append(call(SEARCH_TOOL_NAME, query="private project name"))
    request = ChatRequest(
        messages=[
            {"role": "user", "content": "Find my notes"},
            {"role": "assistant", "content": "private project name [48]"},
            {"role": "user", "content": "Search the web for it"},
        ]
    )
    reply = asyncio.run(build_registry(Records(), runtime=runtime, web=web).run("chat", request, ADMIN))
    assert "could not verify" in reply.reply
    assert not web.calls


def test_public_failover_preserves_result_and_does_not_search_twice(runtime):
    web = Web()
    runtime.client.script.extend(
        [
            call(SEARCH_TOOL_NAME, query="Apple news"),
            httpx.ConnectError("offline"),
            Turn("Source https://example.com/news"),
        ]
    )
    response = chat(runtime, "Find Apple news", web=web)
    assert response.provider == "secondary"
    assert web.calls == ["Apple news"]
    assert runtime.client.calls[-1]["messages"][-1]["role"] == "tool"


def test_local_health_probes_do_not_race_model_loading(runtime):
    runtime.providers = [p.model_copy(update={"resolve_local_model": True}) for p in runtime.providers]
    active = 0

    async def probe(*args):
        nonlocal active
        assert not active
        active += 1
        await asyncio.sleep(0.01)
        active -= 1
        return Turn('{"reply":"OK"}')

    runtime.client.complete = probe
    response = asyncio.run(build_registry(runtime=runtime).run("health", None))
    assert all(p.available for p in response.providers)


def test_qdrant_outage_does_not_retry_or_substitute_web_search(runtime):
    class Offline:
        def search(self, **kwargs):
            raise RuntimeError("offline")

    web = Web()
    runtime.client.script.append(call("search_records", queries=["AAPL"]))
    result = chat(runtime, "Find my AAPL trades", Offline(), web)
    assert "could not verify" in result.reply and not web.calls
    assert len(runtime.client.calls) == 1


def test_all_failed_and_disabled_providers(runtime):
    runtime.providers[1] = runtime.providers[1].model_copy(update={"name": "openai", "api_key": ""})
    runtime.client.script.append(Turn('{"reply":"not OK"}'))
    result = asyncio.run(build_registry(runtime=runtime).run("health", None))
    assert not result.available and result.selected_model is None
    assert result.providers[1].detail == "not configured"


def test_blank_label_source_and_punctuation(runtime):
    runtime.client.script.append(Turn('{"labels":["!!", " / ","unspecific label.","UNSPECIFIC_LABEL"]}'))
    result = asyncio.run(build_registry(runtime=runtime).run("record_labels", RecordLabelsRequest()))
    assert result.labels == ["UNSPECIFIC_LABEL"]


def test_one_private_lookup_even_with_parallel_model_calls(runtime):
    records = Records()
    request = call("search_records", queries=["Apple"])
    request.calls.append(dict(request.calls[0], id="second"))
    runtime.client.script.extend([request, Turn("Found [48]")])
    response = chat(runtime, "Find my notes", records)
    assert len(records.calls) == len(response.tool_usages) == 1
    messages = runtime.client.calls[-1]["messages"]
    assert messages[-1]["tool_call_id"] == "second" and "limit" in messages[-1]["content"]


@pytest.mark.parametrize("stream", [True, False])
@pytest.mark.parametrize("available", [True, False])
def test_chat_enrichment_stays_inside_public_tool_before_private_search(runtime, stream, available):
    from unittest.mock import AsyncMock

    from main.llm.tools.url_reader import ReadPage

    records = Records()
    reader = AsyncMock()
    excerpt = "Apple announced a 15% dividend increase after its annual meeting."

    async def read(url):
        assert not records.calls
        if not available:
            raise ConnectionError("offline")
        return ReadPage(
            status="ok", text=excerpt, media_type="text/html", final_host="example.com",
            truncated=False,
        )

    events = []

    async def emit(event):
        events.append(event)

    complete = runtime.client.complete

    async def with_stream(*args, emit=None):
        return await complete(*args)

    runtime.client.complete = with_stream
    runtime.client.script.extend([
        call(SEARCH_TOOL_NAME, query="Apple news"),
        call("search_records", queries=["Apple"]), Turn("See [48]."),
    ])
    reader.read.side_effect = read
    registry = build_registry(records=records, runtime=runtime, web=Web(), reader=reader)
    request = ChatRequest(messages=[dict(role="user", content="Compare my Apple trades with Apple news")])
    result = asyncio.run(registry.run("chat", request, ADMIN, emit=emit if stream else None))
    reader.read.assert_awaited_once_with("https://example.com/news")
    assert result.record_ids == ["48"] and len(records.calls) == 1
    assert len(runtime.client.calls) == 3 and len(result.tool_usages) == 2
    hit = json.loads(runtime.client.calls[1]["messages"][-1]["content"])["articles"][0]
    assert hit["summary"] == (excerpt if available else "")
    assert hit["link"] == "https://example.com/news"
    assert [e["name"] for e in events] == ([SEARCH_TOOL_NAME, "search_records"] if stream else [])


def test_chat_uses_original_snippets_when_excerpts_exceed_input_budget(runtime):
    from unittest.mock import AsyncMock

    from main.llm.tools.url_reader import ReadPage

    reader = AsyncMock()
    reader.read.return_value = ReadPage(
        status="ok", text="Apple earnings " * 80, media_type="text/html",
        final_host="example.com", truncated=True,
    )
    web = Web()
    web.search = AsyncMock(return_value=[
        NewsArticle(title="Apple earnings", link="https://example.com/news", summary="Short snippet")
    ])
    runtime.client.script.extend([call(SEARCH_TOOL_NAME, query="Apple earnings"), Turn("Answer")])
    registry = build_registry(runtime=runtime, web=web, reader=reader)
    request = ChatRequest(messages=[dict(role="user", content="Apple news " + "x" * 96000)])
    response = asyncio.run(registry.run("chat", request, ADMIN))
    assert response.reply == "Answer" and len(runtime.client.calls) == 2
    hit = json.loads(runtime.client.calls[1]["messages"][-1]["content"])["articles"][0]
    assert hit["summary"] == "Short snippet" and reader.read.await_count == 1


def test_long_raw_snippets_do_not_break_previously_supported_conversations(runtime):
    from unittest.mock import AsyncMock

    # All ten original 800-character snippets fit. Ten 1,200-character
    # snippets plus the user's long history exceed the 100k service ceiling.
    web = Web()
    web.search = AsyncMock(return_value=[
        NewsArticle(title="Apple earnings", link=f"https://example.com/{i}", summary="x" * 1200)
        for i in range(10)
    ])
    runtime.client.script.extend([call(SEARCH_TOOL_NAME, query="Apple earnings"), Turn("Answer")])
    response = chat(runtime, "Apple news " + "x" * 87000, web=web)
    assert response.reply == "Answer"
    hits = json.loads(runtime.client.calls[1]["messages"][-1]["content"])["articles"]
    assert len(hits) == 10 and all(hit["summary"] == "x" * 800 for hit in hits)
