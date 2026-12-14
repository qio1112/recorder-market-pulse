import asyncio
from collections import Counter
from datetime import datetime, timezone
from time import monotonic
from zoneinfo import ZoneInfo

from openai import APIError

from main.data_source.instrument_profile import ProfileResolver
from main.data_source.stock_news import get_default_news_symbols_from_file
from main.llm.providers import NoLlmProviderAvailable
from main.llm.runtime.contracts import Context
from main.llm.runtime.generation import Runtime, log
from main.llm.runtime.usage import NewsBudgetExceeded
from main.llm.schemas import StockNewsSummary, SummarizedArticle
from main.llm.tools.search_enrichment import ReadBatch, SearchEnrichmentService, fits_context
from main.llm.tools.web_search import SearchUnavailable, SearxngMcpSearch
from main.utils.rate_limit import is_rate_limited

from .config import CONFIG
from .feeds import SEARXNG, YAHOO, searxng_news, yahoo_news
from .prompts import ENRICHED_SUMMARY_PROMPT, SUMMARY_PROMPT, WEB_PROMPT, evidence, web_request
from .retrieval import (
    BACKGROUND,
    article_key,
    cited_articles,
    clean_summary,
    matches_news_page,
    merge_stories,
    prior_session_recap,
    query_for,
    select_articles,
    subject_for,
)
from .schemas import EvidenceSummary, Output, Request, WebReport


OPENAI = "OpenAI Web Search"
SEARCH_FAILURES = (SearchUnavailable, NoLlmProviderAvailable, NewsBudgetExceeded, APIError, ValueError)


def tracked_symbols() -> list[str]:
    return list(
        dict.fromkeys(s.strip().upper() for s in get_default_news_symbols_from_file() if s.strip())
    )


class StockNewsService:
    config = CONFIG

    def __init__(
        self, runtime: Runtime, web: SearxngMcpSearch, resolver: ProfileResolver,
        enrichment: SearchEnrichmentService | None = None,
    ):
        self.runtime = runtime
        self.web = web
        self.resolver = resolver
        self.enrichment = enrichment
        # Share capacity across all groups running in this process.
        self.workers = asyncio.Semaphore(self.config.workers)
        self.generations = asyncio.Semaphore(self.config.generations)

    async def openai_news(self, session, profile, now, day, limit, previous):
        # Each pass gets one required search. The service decides when to broaden,
        # including when the model returns stories that fail local verification.
        articles = []
        summarized = []
        unsupported = False
        passes = [("focused", query_for(profile)), ("broader", subject_for(profile))]
        for stage, query in passes[:self.config.max_calls]:
            content = web_request(
                profile, query, day, self.config.timezone, limit - len(articles), stage, previous + articles
            )
            try:
                turn = await session.turn(
                    [{"role": "system", "content": WEB_PROMPT}, {"role": "user", "content": content}],
                    schema=WebReport,
                    web_search_limit=1,
                )
                report = WebReport.model_validate_json(turn.content)
                if report.status == "unavailable" or (report.status == "ok") != bool(report.stories):
                    raise SearchUnavailable("Web search unavailable")
            except SEARCH_FAILURES as exc:
                log.warning(
                    "%s news symbol=%s search=openai pass=%s reason=%s status=%s retained=%d",
                    session.context.trace, profile.symbol, stage, type(exc).__name__,
                    getattr(exc, "status_code", None), len(articles),
                )
                if articles:
                    break
                if isinstance(exc, (APIError, ValueError)):
                    raise SearchUnavailable("Invalid web search response") from exc
                raise

            rejected = Counter()
            candidates = cited_articles(report, turn.sources, day, rejected)
            if report.stories and not candidates:
                unsupported = True
            eligible = select_articles(
                profile, articles + candidates, now, limit, self.config, day, rejected=rejected
            )
            seen = set()
            articles = []
            for article in eligible:
                key = article.summary.casefold()
                if key in seen:
                    rejected["duplicate_summary"] += 1
                    continue
                seen.add(key)
                articles.append(article)
            log.info(
                "%s news symbol=%s search=openai pass=%s status=%s sources=%d candidates=%d "
                "retained=%d rejected=%s",
                session.context.trace, profile.symbol, stage, report.status, len(turn.sources),
                len(report.stories), len(articles), dict(rejected),
            )
            summarized = [
                SummarizedArticle(**article.model_dump(), news_summary=article.summary, search_sources=[OPENAI])
                for article in articles
            ]
            # A repeat of the sole SearXNG story still leaves room for a wider search.
            if len(merge_stories(previous, summarized, limit, self.config)) >= min(2, limit):
                break
        if unsupported and not articles:
            raise SearchUnavailable("No supported web citations")
        return summarized

    async def run(self, request: Request, context: Context) -> Output:
        context.news_budget_usd = request.routing.monthly_budget_usd
        symbols = request.symbols or tracked_symbols()
        cleaned = list(dict.fromkeys(s.strip().upper() for s in symbols if s.strip()))
        semaphore = asyncio.Semaphore(min(request.max_workers, self.config.workers))
        now = context.now.astimezone(ZoneInfo(self.config.timezone))
        day = request.reporting_date or now.date()
        searches = {}
        reads = ReadBatch(deadline=monotonic() + self.config.deadline - self.config.local_timeout_floor)
        active_calls = set()

        async def search(query, window):
            key = (query, window)
            if key not in searches:
                searches[key] = asyncio.create_task(
                    self.web.search(query, news=True, limit=20, news_range=window)
                )
            return await searches[key]

        async def summarize(symbol):
            try:
                async with semaphore, self.workers:
                    return await generate(symbol)
            except Exception as exc:
                log.warning(
                    "%s news symbol=%s reason=%s", context.trace, symbol[:31], type(exc).__name__
                )
                raise

        async def generate(symbol):
            try:
                profile = await self.resolver.resolve(symbol)
            except Exception as exc:
                if not is_rate_limited(exc):
                    raise
                log.warning("%s news symbol=%s profile rate_limited", context.trace, symbol)
                return (
                    StockNewsSummary(
                        symbol=symbol, article_count=0, instrument_resolved=False, rate_limited=True,
                        summary="Instrument verification was temporarily rate limited.",
                    ),
                    None, None, False,
                )
            if not profile:
                return (
                    StockNewsSummary(
                        symbol=symbol,
                        article_count=0,
                        instrument_resolved=False,
                        summary="Insufficient verified information to identify this instrument.",
                    ),
                    None,
                    None,
                    False,
                )
            log.info(
                "%s profile symbol=%s source=%s age_seconds=%d",
                context.trace,
                symbol,
                profile.source,
                (datetime.now(timezone.utc) - profile.retrieved).total_seconds(),
            )
            limit = request.max_news_per_symbol
            session = self.runtime.session(self.config, context)
            searched, unavailable = [], []
            supplemental_model = request.routing.supplemental_model
            web, yahoo = await asyncio.gather(
                searxng_news(search, profile, now, day, limit, self.config, context.trace),
                yahoo_news(profile, now, day, limit, self.config, context.trace),
            )
            limited = web.limited or yahoo.limited
            for name, feed in ((SEARXNG, web), (YAHOO, yahoo)):
                if feed.error is None or feed.articles:
                    searched.append(name)
                if feed.error is not None:
                    unavailable.append(name)

            # An empty ticker feed alone cannot establish that there was no news.
            # Keep genuine outages retryable unless the supplement covers them.
            free_failed = web.error is not None and not (web.articles or yahoo.articles)
            if free_failed and not (limited or supplemental_model):
                raise web.error
            used = []
            if web.articles or yahoo.articles:
                try:
                    used = await summarize_articles(session, profile, symbol, limit, web, yahoo)
                except SEARCH_FAILURES as exc:
                    summary_limited = session.rate_limited or is_rate_limited(exc)
                    if not supplemental_model and not summary_limited:
                        raise
                    limited |= summary_limited
                    free_failed = True
                    log.warning("%s news symbol=%s summary reason=%s", context.trace, symbol, type(exc).__name__)
                limited |= session.rate_limited

            if supplemental_model:
                cloud = None
                try:
                    provider = next(
                        (p for p in self.runtime.providers
                         if p.name == "openai" and p.key == supplemental_model and p.enabled),
                        None,
                    )
                    if provider is None:
                        raise NoLlmProviderAvailable("Supplemental search unavailable")
                    cloud = self.runtime.session(self.config, context, provider)
                    async with self.generations:
                        task = asyncio.current_task()
                        active_calls.add(task)
                        try:
                            extra = await self.openai_news(cloud, profile, now, day, limit, used)
                        finally:
                            active_calls.remove(task)
                    searched.append(OPENAI)
                    if not used:
                        session = cloud
                    used = merge_stories(used, extra, limit, self.config)
                except SEARCH_FAILURES as exc:
                    limited |= is_rate_limited(exc) or (cloud is not None and cloud.rate_limited)
                    if free_failed and not limited:
                        raise
                    log.warning(
                        "%s news symbol=%s supplement=%s retained=%d",
                        context.trace, symbol, type(exc).__name__, len(used),
                    )
                    unavailable.append(
                        f"{OPENAI} (budget limit)" if isinstance(exc, NewsBudgetExceeded) else OPENAI
                    )
                if cloud is not None:
                    limited |= cloud.rate_limited
            log.info(
                "%s news symbol=%s search=%s provider=%s model=%s articles=%d rate_limited=%s",
                context.trace, symbol, searched, session.provider, session.model, len(used), limited,
            )
            summary = "\n\n".join(a.news_summary for a in used)
            if not used and limited:
                summary = f"News coverage for {day.isoformat()} is incomplete due to a rate limit."
            elif not used:
                qualifier = " from the available search" if unavailable else ""
                summary = f"No verified news{qualifier} for {day.isoformat()}."
            return (
                StockNewsSummary(
                    symbol=symbol,
                    summary=summary,
                    article_count=len(used),
                    rate_limited=limited,
                    articles=used,
                    searched_with=searched,
                    unavailable_searches=unavailable,
                ),
                session.provider,
                session.model,
                True,
            )

        async def summarize_articles(session, profile, symbol, limit, web, yahoo):
            # Keep provenance outside the prompt. Credit both sources for an
            # identical URL, even when the feeds have different tracking tags.
            sources = {}
            for article in web.articles:
                engines = ", ".join(article.engines)
                sources[article_key(article.link)] = [f"{SEARXNG} ({engines})" if engines else SEARXNG]
            for article in yahoo.articles:
                sources.setdefault(article_key(article.link), []).append(YAHOO)
            articles = select_articles(
                profile, web.articles + yahoo.articles, now, limit, self.config, day
            )
            # A Yahoo hit may win the merge. Only fetch the URL actually
            # supplied by SearXNG and keep the winning article for attribution.
            prompt = SUMMARY_PROMPT
            content = evidence(profile, articles, day)
            if self.enrichment and web.articles:
                web_urls = {article_key(a.link): a.link for a in web.articles}
                excerpts = await self.enrichment.enrich(
                    articles, reads, seconds=30,
                    url_for=lambda a: web_urls.get(article_key(a.link)),
                    accept=lambda page: matches_news_page(profile, page.text, page.published_at, now, day),
                )
                if excerpts != articles:
                    candidate = evidence(profile, excerpts, day)
                    if fits_context(session, [
                        {"role": "system", "content": ENRICHED_SUMMARY_PROMPT},
                        {"role": "user", "content": candidate},
                    ]):
                        prompt, content = ENRICHED_SUMMARY_PROMPT, candidate

            def validate(output: EvidenceSummary):
                stories = {}
                seen = set()
                rejected = Counter()
                for story in output.stories:
                    if not 1 <= story.article_id <= len(articles):
                        raise ValueError("Unknown article ID")
                    story.summary = clean_summary(story.summary)
                    if not story.summary or "://" in story.summary:
                        raise ValueError("Invalid summary")
                    if BACKGROUND.search(story.summary) or prior_session_recap(story.summary, day):
                        rejected["background_or_recap"] += 1
                        continue
                    key = story.summary.casefold()
                    if story.article_id not in stories and key not in seen:
                        stories[story.article_id] = story
                        seen.add(key)
                    else:
                        rejected["duplicate"] += 1
                log.info(
                    "%s news symbol=%s search=searxng summary_candidates=%d generated=%d "
                    "retained=%d rejected=%s",
                    context.trace, symbol, len(articles), len(output.stories), len(stories), dict(rejected),
                )
                return EvidenceSummary(stories=list(stories.values()))

            async with self.generations:
                output = await session.generate(
                    prompt,
                    content,
                    EvidenceSummary,
                    validate,
                )
            return [
                SummarizedArticle(
                    **articles[story.article_id - 1].model_dump(), news_summary=story.summary,
                    search_sources=sources[article_key(articles[story.article_id - 1].link)],
                )
                for story in output.stories
            ]

        tasks = [asyncio.create_task(summarize(symbol)) for symbol in cleaned]
        try:
            results = await asyncio.gather(*tasks)
        except Exception:
            # A sibling failed. Stop queued work, but let paid requests already in
            # flight settle their usage instead of leaving uncertain reservations.
            for task in tasks:
                if task not in active_calls:
                    task.cancel()
            await asyncio.gather(*active_calls, return_exceptions=True)
            raise
        finally:
            for task in [*tasks, *searches.values()]:
                task.cancel()
            await asyncio.gather(*tasks, *searches.values(), return_exceptions=True)
        if not any(resolved or item.rate_limited for item, _, _, resolved in results):
            raise RuntimeError("No instruments could be verified")
        provider, model = next(((p, m) for _, p, m, _ in results if p), (None, None))
        return Output(
            generated_at=datetime.now(timezone.utc),
            summaries=[r[0] for r in results],
            provider=provider,
            model=model,
        )
