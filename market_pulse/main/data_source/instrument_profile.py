"""Resolve an instrument using quoted metadata before any topical news search."""

import asyncio
import logging
import re
from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from time import monotonic
from typing import Literal
from urllib.parse import urlsplit

import yfinance as yf

from main.utils.rate_limit import RateLimited, is_rate_limited

log = logging.getLogger("uvicorn.error")

BENCHMARK = re.compile(
    r"\b(?:S&P\s*(?:500|400|600)|NASDAQ[- ]?100|Russell\s*(?:1000|2000|3000)|"
    r"Dow Jones Industrial Average|MSCI (?:World|EAFE|Emerging Markets))\b",
    re.I,
)
STRATEGY = re.compile(r"\b(?:inverse|leveraged|ultra(?:pro)?(?:short)?|short|[23]x|bear|bull)\b", re.I)
DEBT = re.compile(
    r"(?:\d+(?:[-–]\d+|\+)?\s*(?:year|yr)|long[- ]term|short[- ]term|intermediate[- ]term)"
    r"\s+(?:U\.?S\.?\s+)?(?:Treasur(?:y|ies)|corporate bond|bond)",
    re.I,
)


@dataclass(frozen=True)
class Profile:
    symbol: str
    kind: Literal["EQUITY", "ETF"]
    name: str
    exposure: str = ""
    exchange: str = ""
    industry: str = ""
    aliases: tuple[str, ...] = ()
    source: str = "yfinance"
    retrieved: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


def _exposure(name: str, description: str, category: str, holdings: tuple[str, ...]) -> str:
    text = f"{name} {description}"
    match = DEBT.search(text) or BENCHMARK.search(text)
    if match:
        subject = match.group()
    elif category and category.lower() not in {"unknown", "other", "n/a"}:
        subject = category
        if re.search(r"\b(blend|growth|value)\b", category, re.I):
            subject += " equities"
    elif len(holdings) >= 2:
        subject = " ".join(holdings[:2])
    else:
        return ""
    strategy = " ".join(dict.fromkeys(STRATEGY.findall(name)))
    return f"{strategy} {subject}".strip()


def from_metadata(symbol: str, data: dict, holdings=()) -> Profile | None:
    if str(data.get("symbol") or "").upper() != symbol:
        return None
    kind = data.get("quoteType")
    name = str(data.get("longName") or data.get("shortName") or "").strip()
    if not name or name.upper() == symbol or kind not in {"EQUITY", "ETF"}:
        return None
    exposure = ""
    if kind == "ETF":
        exposure = _exposure(
            name, data.get("longBusinessSummary") or "", data.get("category") or "", holdings
        )
        if not exposure:
            return None
    return Profile(
        symbol,
        kind,
        name,
        exposure,
        data.get("exchange") or "",
        data.get("industry") or "",
        tuple(filter(None, [data.get("shortName")])),
    )


def fetch_profile(symbol: str) -> Profile | None:
    ticker = yf.Ticker(symbol)
    data = ticker.info or {}
    profile = from_metadata(symbol, data)
    if profile or data.get("quoteType") != "ETF":
        return profile
    funds = ticker.funds_data
    data = dict(
        data, longBusinessSummary=funds.description, category=funds.fund_overview.get("categoryName")
    )
    return from_metadata(symbol, data) or from_metadata(
        symbol, data, tuple(funds.top_holdings["Name"].dropna().head(3))
    )


def from_listing(symbol: str, articles) -> Profile | None:
    """Conservatively match exchange listing titles and exact listing URL symbols."""
    matches = {}
    for article in articles:
        url = urlsplit(article.link)
        host = (url.hostname or "").removeprefix("www.")
        if host not in {"nasdaq.com", "nyse.com"}:
            continue
        path = url.path.rstrip("/").upper()
        if not path.endswith(("/" + symbol, ":" + symbol)):
            continue
        title = article.title
        match = re.match(r"^(.+?)\s*\(" + re.escape(symbol) + r"\)", title, re.I)
        if not match:
            continue
        name = re.sub(r"\s+Common Stock$", "", match[1], flags=re.I).strip()
        if not name or name.upper() == symbol:
            continue
        if "/ETF/" in path or re.search(r"\bETF\b", title):
            exposure = _exposure(name, article.summary, "", ())
            if not exposure:
                continue
            profile = Profile(symbol, "ETF", name, exposure, source=host)
        elif "/STOCKS/" in path or "Common Stock" in title:
            profile = Profile(symbol, "EQUITY", name, source=host)
        else:
            continue
        matches[(profile.name.casefold(), profile.kind, profile.exposure)] = profile
    return next(iter(matches.values())) if len(matches) == 1 else None


class ProfileResolver:
    def __init__(self, search, *, fetch=fetch_profile, capacity=512, equity_ttl=86400, etf_ttl=21600):
        self.search = search
        self.fetch = fetch
        self.capacity = capacity
        self.ttls = {"EQUITY": equity_ttl, "ETF": etf_ttl}
        self.cache = OrderedDict()
        # Bounded lock striping coalesces simultaneous lookups of the same listing.
        self.locks = [asyncio.Lock() for _ in range(64)]

    async def resolve(self, symbol: str) -> Profile | None:
        # Input symbols include the exchange suffix where present.
        if not re.fullmatch(r"[A-Z0-9^][A-Z0-9.=^-]{0,30}", symbol):
            return None
        async with self.locks[hash(symbol) % len(self.locks)]:
            if symbol in self.cache:
                expires, profile = self.cache[symbol]
                if expires > monotonic():
                    self.cache.move_to_end(symbol)
                    return profile
                del self.cache[symbol]
            metadata_limited = False
            try:
                profile = await asyncio.wait_for(asyncio.to_thread(self.fetch, symbol), 12)
            except Exception as exc:
                log.warning("Metadata unavailable symbol=%s reason=%s", symbol, type(exc).__name__)
                metadata_limited = is_rate_limited(exc)
                profile = None
            if not profile:
                try:
                    listings = await self.search.search(
                        f'"{symbol}" issuer ETF holdings site:nasdaq.com OR site:nyse.com'
                    )
                except Exception as exc:
                    if metadata_limited:
                        raise RateLimited("Instrument metadata rate limited") from exc
                    raise
                profile = from_listing(symbol, listings)
                if not profile and metadata_limited:
                    raise RateLimited("Instrument metadata rate limited")
            if profile:
                self.cache[symbol] = (monotonic() + self.ttls[profile.kind], profile)
                if len(self.cache) > self.capacity:
                    self.cache.popitem(last=False)
            return profile
