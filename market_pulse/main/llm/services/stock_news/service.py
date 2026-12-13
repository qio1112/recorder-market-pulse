import asyncio
import re
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from main.data_source.instrument_profile import ProfileResolver
from main.data_source.stock_news import get_default_news_symbols_from_file
from main.llm.runtime.contracts import Context
from main.llm.runtime.generation import Runtime, log
from main.llm.schemas import StockNewsSummary, SummarizedArticle
from main.llm.tools.web_search import SearxngMcpSearch

from .config import CONFIG
from .prompts import SUMMARY_PROMPT, evidence
from .retrieval import (
    BACKGROUND,
    prior_session_recap,
    query_for,
    select_articles,
    subject_for,
)
from .schemas import EvidenceSummary, Output, Request


def clean_summary(text: str) -> str:
    text = " ".join(text.split())
    return re.sub(r"(?<=[.!?])(?:\s*[\[(]\d+(?:,\s*\d+)*[\])](?=\s|$)|\s+\d+$)", "", text.strip())


def tracked_symbols() -> list[str]:
    return list(
        dict.fromkeys(s.strip().upper() for s in get_default_news_symbols_from_file() if s.strip())
    )


class StockNewsService:
    config = CONFIG

    def __init__(self, runtime: Runtime, web: SearxngMcpSearch, resolver: ProfileResolver):
        self.runtime = runtime
        self.web = web
        self.resolver = resolver
        # Share capacity across all groups running in this process.
        self.workers = asyncio.Semaphore(self.config.workers)
        self.generations = asyncio.Semaphore(self.config.generations)

    async def run(self, request: Request, context: Context) -> Output:
        symbols = request.symbols or tracked_symbols()
        cleaned = list(dict.fromkeys(s.strip().upper() for s in symbols if s.strip()))
        semaphore = asyncio.Semaphore(min(request.max_workers, self.config.workers))
        now = context.now.astimezone(ZoneInfo(self.config.timezone))
        day = request.reporting_date or now.date()
        searches = {}

        async def search(query, window):
            key = (query, window)
            if key not in searches:
                searches[key] = asyncio.create_task(
                    self.web.search(query, news=True, limit=20, news_range=window)
                )
            return await searches[key]

        def no_news(symbol):
            return StockNewsSummary(
                symbol=symbol,
                article_count=0,
                summary=f"No verified news for {day.isoformat()}.",
            )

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
            profile = await self.resolver.resolve(symbol)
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
            results = await search(query_for(profile), "day")
            articles = select_articles(profile, results, now, limit, self.config, day)
            if len(articles) < min(2, limit):
                # Some engines reset the day filter at UTC midnight, before the
                # Eastern evening job. Apply the same strict local date cutoff again.
                extra = await search(subject_for(profile), "week")
                articles = select_articles(profile, [*results, *extra], now, limit, self.config, day)
            if not articles:
                return no_news(symbol), None, None, True

            def validate(output: EvidenceSummary):
                stories = {}
                seen = set()
                for story in output.stories:
                    if not 1 <= story.article_id <= len(articles):
                        raise ValueError("Unknown article ID")
                    story.summary = clean_summary(story.summary)
                    if not story.summary or "://" in story.summary:
                        raise ValueError("Invalid summary")
                    if BACKGROUND.search(story.summary) or prior_session_recap(story.summary, day):
                        continue
                    key = story.summary.casefold()
                    if story.article_id not in stories and key not in seen:
                        stories[story.article_id] = story
                        seen.add(key)
                return EvidenceSummary(stories=list(stories.values()))

            session = self.runtime.session(self.config, context)
            async with self.generations:
                output = await session.generate(
                    SUMMARY_PROMPT,
                    evidence(profile, articles, day),
                    EvidenceSummary,
                    validate,
                )
            if not output.stories:
                return no_news(symbol), session.provider, session.model, True
            used = [
                SummarizedArticle(
                    **articles[story.article_id - 1].model_dump(), news_summary=story.summary
                )
                for story in output.stories
            ]
            log.info(
                "%s news symbol=%s provider=%s model=%s articles=%d",
                context.trace,
                symbol,
                session.provider,
                session.model,
                len(used),
            )
            return (
                StockNewsSummary(
                    symbol=symbol,
                    summary="\n\n".join(a.news_summary for a in used),
                    article_count=len(used),
                    articles=used,
                ),
                session.provider,
                session.model,
                True,
            )

        tasks = [asyncio.create_task(summarize(symbol)) for symbol in cleaned]
        try:
            results = await asyncio.gather(*tasks)
        finally:
            for task in [*tasks, *searches.values()]:
                task.cancel()
            await asyncio.gather(*tasks, *searches.values(), return_exceptions=True)
        if not any(resolved for _, _, _, resolved in results):
            raise RuntimeError("No instruments could be verified")
        provider, model = next(((p, m) for _, p, m, _ in results if p), (None, None))
        return Output(
            generated_at=datetime.now(timezone.utc),
            summaries=[r[0] for r in results],
            provider=provider,
            model=model,
        )
