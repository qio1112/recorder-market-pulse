import re
from datetime import date, datetime, timedelta, timezone
from difflib import SequenceMatcher
from email.utils import parsedate_to_datetime
from urllib.parse import parse_qsl, urlencode, urlsplit

from main.data_source.instrument_profile import Profile
from main.llm.schemas import NewsArticle

from .config import NewsSettings


def query_for(profile: Profile) -> str:
    if profile.kind == "ETF":
        return f"{profile.exposure} market news"
    qualifier = profile.industry.split(" - ")[0] or "business"
    return f"{profile.name} {qualifier} news"


def subject_for(profile: Profile) -> str:
    """Short news subject for providers that return few matches for legal names."""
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


def relevant(profile: Profile, text: str) -> bool:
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
    r"what (?:is|does) .{1,60}(?:\bdo\b|\?)|(?:is|remains) (?:a|an|the) (?:[\w-]+ ){0,6}"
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


def select_articles(
    profile: Profile,
    results: list[NewsArticle],
    now: datetime,
    limit: int,
    settings: NewsSettings,
    reporting_date: date | None = None,
) -> list[NewsArticle]:
    urls, headlines, articles = set(), [], []
    dated = []
    for article in results:
        published = _date(article.publish_time, now)
        if (
            published is None
            or published > now
            or published.astimezone(now.tzinfo).date() != (reporting_date or now.date())
        ):
            continue
        if BACKGROUND.search(article.title):
            continue
        dated.append((published, article))
    for published, article in sorted(dated, key=lambda item: item[0], reverse=True):
        if not relevant(profile, _words(article.title + " " + article.summary)):
            continue
        if not re.fullmatch(r'https?://[^\s/?#][^\s<>"]*', article.link, re.I):
            continue
        try:
            url = urlsplit(article.link)
            if not url.hostname or url.username is not None:
                continue
        except ValueError:
            continue
        query = urlencode(
            [
                (k, v)
                for k, v in parse_qsl(url.query)
                if not k.startswith("utm_") and k not in {"fbclid", "gclid"}
            ]
        )
        key = (url.hostname, url.path.rstrip("/"), query)
        title = _words(article.title)
        if key in urls or any(
            SequenceMatcher(None, title, old).ratio() >= settings.headline_similarity
            for old in headlines
        ):
            continue
        headlines.append(title)
        urls.add(key)
        if isinstance(article.publish_time, str) and article.publish_time.lower().endswith(
            (" ago", "just now")
        ):
            article = article.model_copy(
                update={"publish_time": published.astimezone(now.tzinfo).isoformat()}
            )
        articles.append(article)
        if len(articles) >= limit:
            break
    return articles
