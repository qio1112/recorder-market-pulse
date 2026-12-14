"""Best-effort excerpt replacement shared by public search consumers."""

import asyncio
import json
import re
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from time import monotonic
from urllib.parse import urlsplit

from pydantic import ValidationError

from main.llm.runtime.generation import Session, log
from main.llm.schemas import NewsArticle

from .url_reader import ReadPage, UrlReaderMcpClient

_COMMON_WORDS = set(
    "the for and from into you your are that this who why how with what when has was have more "
    "news latest today new about after before".split()
)
_BOILERPLATE = re.compile(
    r"\b(?:accept (?:all )?cookies|manage (?:cookie|privacy) preferences|"
    r"subscribe to (?:read|continue)|sign in to continue|access denied|page not found)\b", re.I
)


@dataclass
class ReadBatch:
    """Only searches within one request may reuse a download, including failures."""

    deadline: float
    tasks: dict[str, asyncio.Task[ReadPage | None]] = field(default_factory=dict)
    failures: int = 0


def fits_context(session: Session, messages: list[dict]) -> bool:
    """Leave space for a repair message and the output before adding optional input."""
    payload = json.dumps(messages, ensure_ascii=False)
    # No provider tokenizer is available here. Use UTF-8 bytes as a conservative
    # token estimate for additional evidence, without changing runtime limits.
    available = session.settings.token_budget - session.tokens - session.settings.max_tokens
    return (
        len(payload) + 256 <= session.settings.input_chars
        and len(payload.encode()) + 256 <= available
    )


def _eligible(url: str | None) -> bool:
    # Leave full destination enforcement to the reader. Skip obvious unsupported
    # inputs, particularly credential-bearing URLs, before crossing its boundary.
    if not url:
        return False
    try:
        parsed = urlsplit(url)
        return (
            parsed.scheme == "https" and bool(parsed.hostname)
            and parsed.username is None and parsed.port in (443, None)
        )
    except ValueError:
        return False


def _terms(value: str) -> set[str]:
    return set(re.findall(r"\w{3,}", value.casefold())) - _COMMON_WORDS


def _rejection_reason(article: NewsArticle, page: ReadPage, url: str) -> str | None:
    # A successfully loaded page might still be a redirect to a home page.
    # Require more detail than the snippet and evidence of the same subject.
    if len(page.text.strip()) <= len(article.summary.strip()):
        return "not_longer"
    if _BOILERPLATE.search(page.text):
        return "boilerplate"
    host = (urlsplit(url).hostname or "").removeprefix("www.")
    if host != page.final_host.lower().removeprefix("www."):
        return "host_mismatch"
    # The extracted body can omit the page heading. An exact title match
    # provides a second signal, but still require overlap with the body.
    title, body = _terms(article.title), _terms(page.text)
    exact_title = article.title.strip().casefold() == (page.title or "").strip().casefold()
    if not title or len(title & body) < (1 if exact_title else min(2, len(title))):
        return "title_mismatch"
    # A longer introduction can still lose the figures or event described
    # by a useful snippet. Prefer the original when the excerpt omits them.
    snippet = _terms(article.summary)
    if len(snippet) >= 5 and len(snippet & body) < 2:
        return "snippet_mismatch"
    figures = r"\d+(?:[.,]\d+)*%?"
    if not set(re.findall(figures, article.summary)).issubset(re.findall(figures, page.text)):
        return "missing_figures"
    return None


class SearchEnrichmentService:
    def __init__(self, reader: UrlReaderMcpClient):
        self.reader = reader
        self._slots = asyncio.Semaphore(4)
        self._inflight = 0

    async def _read(self, batch: ReadBatch, url: str) -> ReadPage | None:
        # Skip excess work across concurrent chat and news requests. A slow
        # reader must never build an unbounded queue behind the search service.
        if self._inflight >= 20:
            return None
        self._inflight += 1
        try:
            async with self._slots:
                if batch.failures >= 3:
                    return None
                page = await self.reader.read(url)
                batch.failures = 0
                return page
        except ValidationError:
            return None
        except Exception as exc:
            # Includes MCP transport exception groups. Don't log the URL,
            # exception message, tool arguments or page contents.
            batch.failures += 1
            log.warning("Reader unavailable reason=%s", type(exc).__name__)
            return None
        finally:
            self._inflight -= 1

    async def enrich(
        self,
        articles: list[NewsArticle],
        batch: ReadBatch,
        *,
        seconds: float,
        url_for: Callable[[NewsArticle], str | None] = lambda a: a.link,
        accept: Callable[[ReadPage], bool] | None = None,
        matched_dates: dict[str, str] | None = None,
    ) -> list[NewsArticle]:
        started = monotonic()
        timeout = min(seconds, batch.deadline - started)
        if timeout <= 0 or not articles:
            return articles

        urls = [url_for(article) for article in articles]
        eligible = dict.fromkeys(url for url in urls if _eligible(url))
        if not eligible:
            return articles
        owned = []
        for url in eligible:
            if url not in batch.tasks:
                task = asyncio.create_task(self._read(batch, url))
                batch.tasks[url] = task
                owned.append(task)
        try:
            done, _ = await asyncio.wait([batch.tasks[url] for url in eligible], timeout=timeout)
        finally:
            # Parallel symbols can share a URL. Cancel only downloads started
            # here and finish cleanup before private chat retrieval may begin.
            for task in owned:
                if not task.done():
                    task.cancel()
            await asyncio.gather(*owned, return_exceptions=True)

        output = list(articles)
        replaced = 0
        # Separate transport failures from readable pages rejected for quality.
        # Use fixed labels so the aggregate cannot disclose a query or source.
        reasons = Counter()
        for index, (article, url) in enumerate(zip(articles, urls)):
            task = batch.tasks.get(url)
            if task is None:
                reasons["ineligible"] += 1
                continue
            if task not in done or task.cancelled():
                reasons["deadline"] += 1
                continue
            try:
                page = task.result()
                if page is None:
                    reasons["no_page"] += 1
                    continue
                reason = _rejection_reason(article, page, url)
                # A matching page can date an undated news hit, even when
                # that date rules the excerpt out of the requested report.
                if not reason and matched_dates is not None and article.publish_time is None and page.published_at:
                    matched_dates[article.link] = page.published_at
                if not reason and accept is not None and not accept(page):
                    reason = "context_mismatch"
                if reason:
                    reasons[reason] += 1
                    continue
                output[index] = article.model_copy(update={"summary": page.text.strip()})
                replaced += 1
            except Exception:
                # A malformed date or destination invalidates only this excerpt.
                reasons["invalid_excerpt"] += 1
        log.info(
            "Reader unique=%d started=%d enriched=%d fallback=%d seconds=%.3f reasons=%s",
            len(eligible), len(owned), replaced, len(articles) - replaced, monotonic() - started,
            dict(reasons),
        )
        return output
