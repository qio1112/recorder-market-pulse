"""Normalize destinations before any page or redirect request."""

import re
from urllib.parse import parse_qsl, urljoin, urlsplit

import httpx

from .destination_policy import DestinationPolicy

_INVALID = re.compile(r"[\s\\\x00-\x1f\x7f-\x9f]|%(?![0-9a-f]{2})|%(?:[01][0-9a-f]|7f|5c)", re.I)
_SECRETS = {
    "access_token", "token", "auth", "authorization", "apikey", "api_key", "password",
    "passwd", "secret", "sessionid", "signature", "sig", "x_amz_signature", "x_goog_signature",
}


def validate_url(value: str, policy: DestinationPolicy, *, base: httpx.URL | None = None) -> httpx.URL:
    """Use the same checks for an initial URL and a relative or absolute Location."""
    try:
        if not value or len(value) > 2048 or _INVALID.search(value):
            raise ValueError
        if base is not None:
            value = urljoin(str(base), value)
        parts = urlsplit(value)
        if (
            parts.scheme != "https" or not parts.hostname
            or any(c in parts.netloc for c in "@%[]")
            or (":" in parts.netloc and parts.netloc.partition(":")[2] != "443")
            or any(k.lower().replace("-", "_") in _SECRETS for k, _ in parse_qsl(parts.query))
        ):
            raise ValueError
    except ValueError:
        raise ValueError("invalid_url") from None
    host = policy.check_host(parts.hostname)
    try:
        url = httpx.URL(parts._replace(netloc=host, fragment="").geturl())
    except (httpx.InvalidURL, UnicodeError):
        raise ValueError("invalid_url") from None
    if len(str(url)) > 2048 or url.raw_host.decode("ascii") != host or url.port is not None:
        raise ValueError("invalid_url")
    return url
