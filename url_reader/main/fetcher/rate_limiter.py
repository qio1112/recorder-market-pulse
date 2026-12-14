"""Small process-local cache of site access rules and request pacing."""

import asyncio
from collections import OrderedDict
from dataclasses import dataclass, field
from email.utils import parsedate_to_datetime
from time import monotonic, time
from urllib.robotparser import RobotFileParser

from main.access import AccessBlocked

USER_AGENT = "RecorderUrlReader/1.0"


@dataclass
class Site:
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    rules: RobotFileParser | None = None
    expires: float = 0
    blocked_until: float = 0
    last_request: float = 0

    def set_rules(self, data: bytes):
        # Feed only bounded text to the standard parser. Its own read() method
        # would make an uncontrolled network request outside the proxy.
        rules = RobotFileParser()
        try:
            rules.parse(data.decode("utf-8-sig").splitlines())
        except ValueError:
            raise AccessBlocked("robots_invalid") from None
        self.rules, self.expires = rules, monotonic() + 3600

    async def pace(self):
        if self.blocked_until > monotonic():
            raise ValueError("rate_limited")
        delay = 0.25
        if self.rules:
            delay = max(delay, self.rules.crawl_delay(USER_AGENT) or 0)
            rate = self.rules.request_rate(USER_AGENT)
            if rate and rate.requests:
                delay = max(delay, rate.seconds / rate.requests)
        wait = self.last_request + delay - monotonic()
        if wait > 0:
            await asyncio.sleep(wait)
        self.last_request = monotonic()

    def backoff(self, retry_after: str):
        try:
            delay = (int(retry_after) if retry_after.isdecimal()
                     else parsedate_to_datetime(retry_after).timestamp() - time())
            self.blocked_until = monotonic() + max(1, delay)
        except (ValueError, TypeError, OverflowError, OSError):
            self.blocked_until = monotonic() + 60


class Sites:
    def __init__(self):
        self._cache: OrderedDict[str, Site] = OrderedDict()

    def get(self, host: str) -> Site:
        if host in self._cache:
            self._cache.move_to_end(host)
        else:
            if len(self._cache) >= 64:
                for old, site in self._cache.items():
                    if not site.lock.locked() and site.blocked_until <= monotonic():
                        del self._cache[old]
                        break
                else:
                    raise ValueError("busy")
            self._cache[host] = Site()
        return self._cache[host]
