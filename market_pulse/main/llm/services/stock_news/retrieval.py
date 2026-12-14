import re
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from difflib import SequenceMatcher
from email.utils import parsedate_to_datetime
from itertools import zip_longest
from urllib.parse import urlsplit

from main.data_source.instrument_profile import Profile
from main.data_source.news_inputs import Topic
from main.llm.schemas import NewsArticle, SummarizedArticle

from .config import NewsSettings
from .schemas import WebReport

YAHOO = "Yahoo Finance"


def log_subject(profile: Profile | Topic) -> str:
    # A topic is a user-entered search query. Diagnostics only need its type.
    return "topic" if isinstance(profile, Topic) else profile.symbol


def query_for(profile: Profile | Topic) -> str:
    if isinstance(profile, Topic):
        return profile.name
    if profile.kind == "ETF":
        return f"{profile.exposure} market news"
    qualifier = profile.industry.split(" - ")[0] or "business"
    return f"{profile.name} {qualifier} news"


def subject_for(profile: Profile | Topic) -> str:
    """Short news subject for providers that return few matches for legal names."""
    if isinstance(profile, Topic):
        return profile.name
    if profile.kind == "ETF":
        return profile.exposure
    subject = re.sub(r"(?i)(?:\.com)?[,\s]+(?:inc|corporation|corp|ltd|plc)\.?$", "", profile.name)
    return subject if subject.upper() != profile.symbol else profile.name


def _date(value, now: datetime) -> datetime | None:
    if not value:
        return None
    try:
        if isinstance(value, str):
            value = value.strip()
            relative = re.fullmatch(r"(\d{1,4})\s+(second|minute|hour|day)s?\s+ago", value, re.I)
            if relative:
                amount, unit = relative.groups()
                elapsed = timedelta(**{unit.lower() + "s": int(amount)})
                return now.astimezone(timezone.utc) - elapsed
            if value.lower() == "just now":
                return now
            if re.fullmatch(r"\d{4}-\d\d-\d\d", value):
                return datetime.fromisoformat(value).replace(tzinfo=now.tzinfo)
        if isinstance(value, int) or str(value).isdigit():
            epoch = int(value)
            return datetime.fromtimestamp(epoch / 1000 if epoch > 10**11 else epoch, timezone.utc)
        try:
            parsed = datetime.fromisoformat(value)
        except ValueError:
            parsed = parsedate_to_datetime(value)
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    except (ValueError, TypeError, OverflowError, OSError):
        return None


def _words(value: str) -> str:
    value = re.sub(r"\bs\s*&\s*p\s*(?=\d)", "sp ", value.casefold())
    value = re.sub(r"\b(nasdaq|russell)(?=\d)", r"\1 ", value)
    return " ".join(re.findall(r"\w+", value))


def relevant(profile: Profile | Topic, text: str) -> bool:
    if isinstance(profile, Topic):
        # Topic results may use inflections, translations or unspaced scripts.
        # The summary step checks the subject without requiring an issuer alias.
        return True
    if profile.kind == "ETF":
        words = set(_words(profile.exposure).split()) - {
            "short",
            "ultra",
            "long",
            "term",
            "inverse",
            "leveraged",
            "bear",
            "bull",
            "2x",
            "3x",
        }
        return bool(words) and len(words.intersection(text.split())) >= max(1, (len(words) * 2 + 2) // 3)
    ticker = _words(profile.symbol)
    for name in (profile.name, *profile.aliases):
        brand = re.split(
            r"\b(?:inc|corp|corporation|company|plc|ltd|limited|common stock)\b",
            name,
            maxsplit=1,
            flags=re.I,
        )[0].strip(", ")
        # Preserve the verified legal and domain names when shortening would leave
        # just the ticker (for example, Wix.com Ltd. → Wix.com → WIX).
        for variant in (name, brand, re.sub(r"\.com$", "", brand, flags=re.I)):
            key = _words(variant)
            if key and key != ticker and f" {key} " in f" {text} ":
                return True
    return False


BACKGROUND = re.compile(
    r"\b(?:company (?:overview|profile|history)|fund (?:overview|profile)|stock quote|"
    r"what (?:is|does) .{1,60}(?:\bdo\b|\?\s*$)|(?:is|remains) (?:a|an|the) (?:[\w-]+ ){0,6}"
    r"(?:company|corporation|manufacturer|provider|leader|fund|ETF|index|retailer|developer|"
    r"conglomerate|enterprise|giant|business|platform|firms?|producer|supplier)\b|"
    r"(?:is|remains) (?:one of|among) the (?:world|largest|leading)|"
    r"(?:was founded|is headquartered|specializes in|is known for|is based in|"
    r"tracks (?:the )?|seeks to (?:track|replicate)|primarily invests in|"
    r"designs and (?:sells|develops|manufactures)|"
    r"(?:provides|offers|develops|manufactures|sells) (?:a (?:wide |broad )?range of |"
    r"a variety of |a suite of |software|cloud services|semiconductors|consumer electronics)))",
    re.I,
)


_PAST_MOVE = re.compile(
    r"\b(?:rose|fell|dropped|gained|lost|rallied|closed|slid|declined|jumped|plunged|climbed|ended)"
    r"\b[^.!?]{0,70}(?:\.\d+[^.!?]{0,50})?\bon (Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday)\b",
    re.I,
)


def prior_session_recap(text: str, day: date) -> bool:
    """Catch older market moves presented as the lead event of a new story."""
    match = _PAST_MOVE.search(re.split(r"[.!?]\s+", text, maxsplit=1)[0])
    return bool(match and match[1].lower() != day.strftime("%A").lower())


def on_reporting_day(value, now: datetime, day: date) -> bool:
    published = _date(value, now)
    return published is not None and published <= now and published.astimezone(now.tzinfo).date() == day


def matches_news_page(profile: Profile | Topic, text: str, published_at: str | None, now: datetime, day: date) -> bool:
    """Reject conflicting reader evidence without changing the selected story."""
    if published_at and not on_reporting_day(published_at, now, day):
        return False
    return relevant(profile, _words(text)) and not prior_session_recap(text, day)


def apply_page_dates(
    articles: list[NewsArticle], dates: dict[str, str], now: datetime, day: date,
) -> list[NewsArticle]:
    """Fill missing times only. A failed read never invalidates a search snippet."""
    results = []
    for article in articles:
        stamp = dates.get(article.link)
        if article.publish_time is None and stamp:
            if not on_reporting_day(stamp, now, day):
                continue
            article = article.model_copy(update={"publish_time": stamp})
        results.append(article)
    return sorted(results, key=lambda article: article.publish_time is None)


def article_key(link: str):
    """Compare article URLs without rewriting the original source saved in a record."""
    if not re.fullmatch(r'https?://[^\s/?#][^\s<>"\\]*', link, re.I):
        return None
    try:
        url = urlsplit(link)
        if not url.hostname or url.username is not None:
            return None
        port = url.port
    except ValueError:
        return None
    if port == (443 if url.scheme == "https" else 80):
        port = None
    # Ignore known tracking parameters and fragments only. Retain distinguishing
    # query values, encoded characters and repeated keys in their original order.
    query = tuple(
        part for part in url.query.split("&")
        if part and not re.match(r"^(?:utm_[^=]*|fbclid|gclid)(?:=|$)", part, re.I)
    )
    path = url.path.removesuffix("/")
    return url.scheme, url.hostname, port, path, query


def clean_summary(text: str) -> str:
    text = " ".join(text.split())
    return re.sub(r"(?<=[.!?])(?:\s*[\[(]\d+(?:,\s*\d+)*[\])](?=\s|$)|\s+\d+$)", "", text.strip())


def story_priority(article: SummarizedArticle) -> int:
    """Preserve model order within each source tier, including in combined mode."""
    if YAHOO in article.search_sources:
        return 0
    return 1 if article.publish_time is not None else 2


def merge_stories(
    primary: list[SummarizedArticle], supplemental: list[SummarizedArticle],
    limit: int, settings: NewsSettings,
) -> list[SummarizedArticle]:
    """Share the limit between providers and credit both for a matching source."""
    by_url = {}
    titles, paragraphs = [], set()
    interleaved = (item for pair in zip_longest(primary, supplemental) for item in pair if item is not None)
    for article in sorted(interleaved, key=story_priority):
        key = article_key(article.link)
        if key in by_url:
            saved = by_url[key]
            saved.search_sources = list(dict.fromkeys(saved.search_sources + article.search_sources))
            continue
        title = _words(article.title)
        paragraph = _words(article.news_summary)
        if len(by_url) >= limit or paragraph in paragraphs or any(
            SequenceMatcher(None, title, old).ratio() >= settings.headline_similarity
            for old in titles
        ):
            continue
        by_url[key] = article.model_copy()
        titles.append(title)
        paragraphs.add(paragraph)
    return list(by_url.values())


def cited_articles(report: WebReport, sources: set[str], day: date, rejected: Counter):
    """Match only against this search's citations. Always save the actual tool URL."""
    links = {}
    for link in sorted(sources):
        key = article_key(link)
        if key is not None:
            links.setdefault(key, link)

    candidates = []
    for story in report.stories:
        link = links.get(article_key(story.link))
        if not link:
            rejected["uncited"] += 1
            continue
        summary = clean_summary(story.summary)
        if not story.title.strip() or not summary or "://" in summary:
            rejected["invalid_story"] += 1
            continue
        if BACKGROUND.search(summary) or prior_session_recap(summary, day):
            rejected["background_or_recap"] += 1
            continue
        if not re.fullmatch(
            r"\d{4}-\d{2}-\d{2}(?:T.+(?:Z|[+-]\d{2}:?\d{2}))?", story.publish_time
        ):
            rejected["invalid_date"] += 1
            continue
        candidates.append(NewsArticle(
            title=story.title, publisher=story.publisher, publish_time=story.publish_time,
            link=story.link if story.link in sources else link, summary=summary,
        ))
    return candidates


def select_articles(
    profile: Profile | Topic,
    results: list[NewsArticle],
    now: datetime,
    limit: int,
    settings: NewsSettings,
    reporting_date: date | None = None,
    *,
    allow_undated: bool = False,
    rejected: Counter | None = None,
) -> list[NewsArticle]:
    if rejected is None:
        rejected = Counter()
    day = reporting_date or now.date()
    dated, undated = [], []
    outside_day = set()
    for article in results:
        published = _date(article.publish_time, now)
        if published is not None and (published > now or published.astimezone(now.tzinfo).date() != day):
            outside_day.add(article_key(article.link))
            rejected["outside_date"] += 1
            continue
        if BACKGROUND.search(article.title):
            rejected["background"] += 1
            continue
        if not relevant(profile, _words(article.title + " " + article.summary)):
            rejected["irrelevant"] += 1
            continue
        if published is None:
            # Do not treat an unsupported timestamp (e.g. "3 weeks ago")
            # as a missing date and accidentally revive a stale story.
            stamp = article.publish_time
            missing = stamp is None or str(stamp).strip().lower() in {"", "unknown", "undated", "n/a"}
            # A live feed can fill gaps in today's report, but cannot establish
            # what was current on an earlier reporting day during a retry.
            if allow_undated and missing and day == now.date():
                undated.append(article.model_copy(update={"publish_time": None}))
            else:
                rejected["undated" if missing else "invalid_date"] += 1
            continue
        if isinstance(article.publish_time, str) and article.publish_time.lower().endswith(
            (" ago", "just now")
        ):
            article = article.model_copy(
                update={"publish_time": published.astimezone(now.tzinfo).isoformat()}
            )
        dated.append((published, article))
    ranked = [article for _, article in sorted(dated, key=lambda item: item[0], reverse=True)]
    # The two searches can return the same URL with different metadata.
    for article in undated:
        if article_key(article.link) in outside_day:
            rejected["outside_date"] += 1
        else:
            ranked.append(article)
    return distinct_articles(ranked, limit, settings, rejected)


def distinct_articles(
    ranked: list[NewsArticle], limit: int, settings: NewsSettings, rejected: Counter | None = None,
) -> list[NewsArticle]:
    """Keep the first eligible copy of each story in the caller's preferred order."""
    if rejected is None:
        rejected = Counter()
    urls, headlines, articles = set(), [], []
    for article in ranked:
        key = article_key(article.link)
        if key is None:
            rejected["invalid_url"] += 1
            continue
        title = _words(article.title)
        if key in urls or any(
            SequenceMatcher(None, title, old).ratio() >= settings.headline_similarity
            for old in headlines
        ):
            rejected["duplicate"] += 1
            continue
        if len(articles) >= limit:
            rejected["limit"] += 1
            continue
        headlines.append(title)
        urls.add(key)
        articles.append(article)
    return articles
