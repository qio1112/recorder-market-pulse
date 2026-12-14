"""Recognize upstream throttling even across SDK and MCP exception wrappers."""

import re


class RateLimited(RuntimeError):
    pass


_LIMIT = re.compile(
    r"\b(?:too many requests|rate[ _-]?limit(?:ed|ing|[ _-]exceeded)?|"
    r"(?:http(?: status)?|status(?: code)?|error(?: code)?)[: ]+429)\b|^429\b", re.I
)


def rate_limit_message(message: str) -> bool:
    return bool(_LIMIT.search(message))


def is_rate_limited(error: BaseException) -> bool:
    pending = [error]
    visited = set()
    while pending:
        exc = pending.pop()
        if id(exc) in visited:
            continue
        visited.add(id(exc))
        if isinstance(exc, RateLimited):
            return True
        if isinstance(exc, BaseExceptionGroup):
            pending.extend(exc.exceptions)
        response = getattr(exc, "response", None)
        status = getattr(exc, "status_code", None) or getattr(response, "status_code", None)
        if status == 429 or getattr(getattr(exc, "error", None), "code", None) == 429:
            return True
        if not status and rate_limit_message(str(exc)):
            return True
        if exc.__cause__ is not None:
            pending.append(exc.__cause__)
    return False
