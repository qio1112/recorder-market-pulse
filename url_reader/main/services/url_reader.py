"""One deadline includes admission, redirects, download and offline extraction."""

import asyncio
import logging
from time import monotonic
from typing import get_args

from main.access import AccessBlocked
from main.extractor.worker import extract
from main.fetcher.http_client import Downloader
from main.schemas import PageText, Reason, Rejection

log = logging.getLogger("url_reader")
REASONS = frozenset(get_args(Reason))


class UrlReader:
    def __init__(self, downloader: Downloader, *, concurrency=4, waiting=16, timeout=15):
        self.downloader = downloader
        self._slots = asyncio.Semaphore(concurrency)
        self._capacity = concurrency + waiting
        self._active = 0
        self.timeout = timeout

    async def read(self, url: str) -> PageText | Rejection:
        if self._active >= self._capacity:
            return Rejection(reason="busy")
        self._active += 1
        started = monotonic()
        detail = ""
        try:
            async with asyncio.timeout(self.timeout), self._slots:
                page = await self.downloader.fetch(url)
                fields = await extract(page.data, page.media_type, page.charset)
                result = PageText(media_type=page.media_type, final_host=page.final_host, **fields)
        except TimeoutError:
            result = Rejection(reason="timeout")
        except AccessBlocked as exc:
            result = Rejection(reason="access_blocked")
            detail = f" reason={exc.detail}"
        except ValueError as exc:
            # Publisher text, URL parameters and validation errors stay out of logs and MCP.
            reason = str(exc)
            result = Rejection(reason=reason if reason in REASONS else "unavailable")
        except Exception as exc:
            log.warning("read failed type=%s", type(exc).__name__)
            result = Rejection(reason="unavailable")
        finally:
            self._active -= 1
        log.info(
            "read outcome=%s%s seconds=%.3f chars=%d truncated=%s",
            result.reason if isinstance(result, Rejection) else "ok", detail, monotonic() - started,
            len(result.text) if isinstance(result, PageText) else 0,
            isinstance(result, PageText) and result.truncated,
        )
        return result
