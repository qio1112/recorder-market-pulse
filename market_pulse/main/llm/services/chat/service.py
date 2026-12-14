import re
from time import monotonic

from main.llm.runtime.agent import Agent, EvidenceError, Execution
from main.llm.runtime.contracts import Context, Tool
from main.llm.runtime.generation import Runtime
from main.llm.tools.record_search import (
    QdrantRecordSearch,
    RecordSearchUnavailable,
    create_qdrant_search_tool,
)
from main.llm.tools.search_enrichment import ReadBatch, SearchEnrichmentService, fits_context
from main.llm.tools.web_search import (
    SEARCH_TOOL_NAME,
    SearchUnavailable,
    SearxngMcpSearch,
    WebQuery,
    WebResults,
)

from .config import CONFIG
from .prompts import system_prompt
from .routing import record_search_requested
from .schemas import Output, Request


class EmptySearch(EvidenceError):
    """The search completed but had no usable sources."""


def sources(history: list[Execution]) -> tuple[set[str], set[str]]:
    ids = set()
    links = set()
    for step in history:
        if step.name == "search_records":
            ids.update(
                r.record_id for r in step.result.records if r.record_id.strip() and r.text.strip()
            )
        elif step.name == SEARCH_TOOL_NAME:
            links.update(
                a.link
                for a in step.result.articles
                if a.link.strip() and (a.title.strip() or a.summary.strip())
            )
    return ids, links


def check_results(history: list[Execution]) -> None:
    # Check the whole batch before the next model turn can stream an unsupported answer.
    ids, links = sources(history)
    searched = {step.name for step in history}
    if SEARCH_TOOL_NAME in searched and not links:
        raise EmptySearch("I found no web results to verify the requested information.")
    if "search_records" in searched and not ids:
        raise EmptySearch("I found no matching Recorder records for this request.")


def linked_record_ids(reply: str, history: list[Execution]) -> list[str]:
    """Identify links for the UI without changing or rejecting the reply."""
    ids, _ = sources(history)
    groups = re.findall(r"\[\s*([0-9]+(?:\s*,\s*[0-9]+)*)\s*\](?!\(|:\s*https?://)", reply, re.I)
    cited = (value.strip() for group in groups for value in group.split(","))
    return sorted(ids.intersection(cited))


def usage(step: Execution) -> str:
    if step.name == "search_records":
        queries = ", ".join(repr(q) for q in step.result.queries)
        return f"Used qdrant tool to search [{queries}]"
    return f"Used web search tool for '{step.arguments.query}'"


class ChatService:
    config = CONFIG

    def __init__(
        self, runtime: Runtime, web: SearxngMcpSearch, records: QdrantRecordSearch | None,
        enrichment: SearchEnrichmentService | None = None,
    ):
        self.runtime = runtime
        self.web = web
        self.records = records
        self.enrichment = enrichment

    async def run(self, request: Request, context: Context) -> Output:
        auth = context.auth
        force = request.include_related_records or (request.chat_mode or "").strip().upper() in {
            "RECORD_AGENT",
            "RELATED_CONTEXT",
        }
        question = next((m.content for m in reversed(request.messages) if m.role == "user"), "")
        wants_records = force or record_search_requested(request.messages)
        current = re.search(
            r"\b(news|headlines|web search|search the web|public facts|stock price)\b", question, re.I
        )
        if not wants_records:
            current = current or re.search(r"\b(latest|today|currently)\b", question, re.I)
        if wants_records and not (auth and auth.is_admin and self.records):
            return Output(reply="I cannot access Recorder records for this request.")

        settings = (
            self.config.model_copy(update={"max_tokens": self.config.legacy_tokens})
            if force
            else self.config
        )
        session = self.runtime.session(settings, context)
        # Spend at most five seconds on reading, across all public searches.
        # Keep the last ten seconds of the workflow for the answer.
        reads = ReadBatch(deadline=monotonic() + settings.deadline - 10)
        read_seconds = 5.0
        snippets = {}
        tools = []
        required = [SEARCH_TOOL_NAME] if current else []
        private_history = any(record_search_requested([m]) for m in request.messages if m.role == "user")

        def eligible(tool, history):
            if wants_records and current:
                # Complete public retrieval before introducing confidential evidence.
                return tool.name == ("search_records" if history else SEARCH_TOOL_NAME)
            return True

        async def web_search(args: WebQuery) -> WebResults:
            nonlocal read_seconds
            # Never send a query derived from retrieved private records to a public tool.
            if session.private or re.search(r"\b(my|our|mine|recorder|private)\b", args.query, re.I):
                raise SearchUnavailable("Private context")
            if private_history or wants_records:
                public_words = set(re.findall(r"\w+", question.lower())) | {
                    "stock",
                    "news",
                    "price",
                    "latest",
                    "earnings",
                    "market",
                    "today",
                    "recent",
                    "headlines",
                    "updates",
                    "current",
                    "corporation",
                    context.now.strftime("%B").lower(),
                    str(context.now.year),
                    str(context.now.day),
                }
                if set(re.findall(r"\w+", args.query.lower())) - public_words or re.search(
                    r"\b(notes?|trades?|records?|portfolio|holdings|positions?|journal|bought|sold)\b",
                    args.query,
                    re.I,
                ):
                    raise SearchUnavailable("Unverified public terms")
            original = await self.web.search(args.query)
            articles = original
            if self.enrichment:
                started = monotonic()
                articles = await self.enrichment.enrich(original, reads, seconds=read_seconds)
                read_seconds -= monotonic() - started
            result = WebResults(articles=articles)
            if articles != original or any(len(a.summary) > 800 for a in original):
                # Even raw search snippets can now be longer. Keep the former
                # 800-character ceiling available for near-limit conversations.
                snippets[result.model_dump_json()] = WebResults(articles=[
                    a.model_copy(update={"summary": a.summary[:800]}) for a in original
                ]).model_dump_json()
            return result

        def check_evidence(history):
            check_results(history)
            # Subsequent tool calls (including private records) may consume
            # the headroom that was available at the first search.
            if snippets and not fits_context(session, messages):
                for message in messages:
                    if message["role"] == "tool":
                        content = message["content"]
                        message["content"] = snippets.get(content, content)
                snippets.clear()

        if not wants_records or current:
            tools.append(
                Tool(
                    SEARCH_TOOL_NAME,
                    "Look up public facts. Use only public query terms.",
                    WebQuery,
                    web_search,
                    limit=self.config.web_calls,
                )
            )
        if wants_records:
            record_tool = create_qdrant_search_tool(user_id=auth.user_id, search=self.records)
            tools.append(record_tool)
            required.append(record_tool.name)

        prompt = system_prompt(context.now.date(), force, wants_records and current)
        messages = [{"role": "system", "content": prompt}]
        messages.extend(m.model_dump() for m in request.messages if m.role != "system")
        agent = Agent(session, tools)
        try:
            answer = await agent.run(
                messages,
                required=required,
                eligible=eligible,
                check_results=check_evidence,
            )
        except EmptySearch as exc:
            answer = str(exc)
        except (SearchUnavailable, RecordSearchUnavailable, EvidenceError):
            answer = "I could not verify the requested information with the available search tools."
        return Output(
            reply=answer,
            record_ids=linked_record_ids(answer, agent.history),
            tool_usages=[usage(step) for step in agent.history],
            provider=session.provider,
            model=session.model,
        )
