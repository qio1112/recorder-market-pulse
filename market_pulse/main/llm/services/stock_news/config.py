import os

from main.llm.runtime.contracts import Settings


def worker_limit(name: str, default: int) -> int:
    try:
        return min(4, max(1, int(os.getenv(name, str(default)))))
    except ValueError:
        return default


class NewsSettings(Settings):
    timezone: str = os.getenv("APP_TIMEZONE") or "America/New_York"
    headline_similarity: float = 0.9
    workers: int = worker_limit("STOCK_NEWS_MAX_CONCURRENT_AGENTS", 4)
    generations: int = worker_limit("STOCK_NEWS_MAX_CONCURRENT_GENERATIONS", 2)


CONFIG = NewsSettings(
    key="stock_news",
    mode="pipeline",
    deadline=45 * 60,
    local_timeout_floor=300,
    max_tokens=3000,
    tools=("searxng_web_search", "web_search"),
    max_calls=2,
)
