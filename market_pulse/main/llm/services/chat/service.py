import re

from main.llm.runtime.agent import Agent, EvidenceError, Execution
from main.llm.runtime.contracts import Context, Tool
from main.llm.runtime.generation import Runtime
from main.llm.tools.record_search import (
    QdrantRecordSearch,
    RecordSearchUnavailable,
    create_qdrant_search_tool,
)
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


def citations_valid(reply: str, history: list[Execution]) -> bool:
    ids, links = sources(history)
    cited = set(re.findall(r"\[(\d+)\]", reply))
    urls = {url.rstrip(".,;:!?)") for url in re.findall(r'https?://[^\s<>\]"]+', reply)}
    searched = {step.name for step in history}
    if ("search_records" in searched and not cited) or (SEARCH_TOOL_NAME in searched and not urls):
        return False
    return cited <= ids and urls <= {u.rstrip(".,;:!?)") for u in links}


def usage(step: Execution) -> str:
    if step.name == "search_records":
        queries = ", ".join(repr(q) for q in step.result.queries)
        return f"Used qdrant tool to search [{queries}]"
    return f"Used web search tool for '{step.arguments.query}'"


class ChatService:
    config = CONFIG

    def __init__(self, runtime: Runtime, web: SearxngMcpSearch, records: QdrantRecordSearch | None):
        self.runtime = runtime
        self.web = web
        self.records = records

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
        tools = []
        required = [SEARCH_TOOL_NAME] if current else []
        private_history = any(record_search_requested([m]) for m in request.messages if m.role == "user")

        def eligible(tool, history):
            if wants_records and current:
                # Complete public retrieval before introducing confidential evidence.
                return tool.name == ("search_records" if history else SEARCH_TOOL_NAME)
            return True

        async def web_search(args: WebQuery) -> WebResults:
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
            return WebResults(articles=await self.web.search(args.query))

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
                validate=citations_valid,
                eligible=eligible,
                check_results=check_results,
            )
        except EmptySearch as exc:
            answer = str(exc)
        except (SearchUnavailable, RecordSearchUnavailable, EvidenceError):
            answer = "I could not verify the requested information with the available search tools."
        return Output(
            reply=answer,
            tool_usages=[usage(step) for step in agent.history],
            provider=session.provider,
            model=session.model,
        )
