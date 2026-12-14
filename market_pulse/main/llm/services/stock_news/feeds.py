"""Retrieve and verify daily news candidates before any summary model is called."""

import asyncio
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

from main.data_source.news_inputs import Topic
from main.data_source.stock_news import get_symbol_news
from main.llm.runtime.generation import log
from main.llm.schemas import NewsArticle
from main.llm.tools.web_search import SearchDegraded, SearchUnavailable
from main.utils.rate_limit import is_rate_limited

from .retrieval import article_key, log_subject, query_for, select_articles, subject_for

SEARXNG = "SearXNG"

# A timed-out yfinance call can keep running. Bound the actual blocking
# calls across all groups, including those still finishing after timeout.
_YAHOO_POOL = ThreadPoolExecutor(max_workers=2, thread_name_prefix="yahoo-news")


@dataclass
class Feed:
    articles: list[NewsArticle]
    error: Exception | None = None

    @property
    def limited(self):
        return self.error is not None and is_rate_limited(self.error)


def yahoo_articles(symbol: str) -> list[NewsArticle]:
    articles = []
    for row in get_symbol_news(symbol, max_news=10):
        title = str(row.get("title") or "").strip()
        link = str(row.get("link") or "").strip()
        if not title or len(link) > 2048 or article_key(link) is None:
            continue
        stamp = row.get("publish_time")
        articles.append(NewsArticle(
            title=title[:300], link=link, publisher=str(row.get("publisher") or "")[:150],
            publish_time=stamp if isinstance(stamp, (int, str)) else None,
            summary=str(row.get("summary") or "")[:800],
        ))
    return articles


async def yahoo_news(profile, now, day, limit, config, trace) -> Feed:
    symbol = profile.symbol
    try:
        pending = asyncio.get_running_loop().run_in_executor(_YAHOO_POOL, yahoo_articles, symbol)
        results = await asyncio.wait_for(pending, timeout=12)
    except Exception as exc:
        log.warning("%s news symbol=%s search=yahoo reason=%s", trace, symbol, type(exc).__name__)
        return Feed([], exc)
    rejected = Counter()
    items = select_articles(profile, results, now, limit, config, day, rejected=rejected)
    log.info(
        "%s news symbol=%s search=yahoo candidates=%d retained=%d rejected=%s",
        trace, symbol, len(results), len(items), dict(rejected),
    )
    return Feed(items)


async def searxng_news(search, profile, now, day, limit, config, trace) -> Feed:
    symbol = log_subject(profile)
    # The day filter can be empty after UTC midnight. The short week query
    # recovers local-day articles. An unrestricted pass includes engines
    # without time-range support, still subject to the same date checks.
    results = []
    articles = []
    successful = False
    subject = subject_for(profile)
    # For topics only the time window changes. Preserve the original language.
    broad = query_for(profile) if isinstance(profile, Topic) or profile.kind == "ETF" else f"{subject} news"
    for query, window in ((subject, "week"), (broad, None)):
        try:
            extra = await search(query, window)
        except Exception as exc:
            if not isinstance(exc, SearchUnavailable) and not is_rate_limited(exc):
                raise
            log.warning(
                "%s news symbol=%s search=searxng window=%s reason=%s retained=%d",
                trace, symbol, window or "all", type(exc).__name__, len(articles),
            )
            if is_rate_limited(exc):
                return Feed(articles, exc)
            if isinstance(exc, SearchDegraded) and window == "week":
                continue
            if articles or (successful and isinstance(exc, SearchDegraded)):
                break
            return Feed([], exc)
        successful = True
        results.extend(extra)
        rejected = Counter()
        articles = select_articles(
            profile, results, now, limit, config, day, allow_undated=True, rejected=rejected
        )
        undated = sum(article.publish_time is None for article in articles)
        log.info(
            "%s news symbol=%s search=searxng window=%s candidates=%d retained=%d undated=%d rejected=%s",
            trace, symbol, window or "all", len(results), len(articles), undated, dict(rejected),
        )
        # Give the second search a chance to replace provisional undated hits.
        if len(articles) - undated >= limit:
            break
    return Feed(articles)
