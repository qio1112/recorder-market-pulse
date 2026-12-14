"""The file, API and retry plan use the same unambiguous row key."""

import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass

TOPIC_PREFIX = "topic:"
TICKER = re.compile(r"\^?[A-Z0-9][A-Z0-9.=^-]{0,29}")
MAX_TOPIC_CHARS = 300  # Same search phrase limit as WebQuery.


@dataclass(frozen=True)
class Topic:
    name: str


def news_row(raw: str) -> str:
    # Only trim ordinary spaces. A pasted line break or tab must not become
    # part of a query or turn into a second row when saved.
    row = raw.strip(" ")
    if not row.lower().startswith(TOPIC_PREFIX):
        if not row.isascii() or not TICKER.fullmatch(row.upper()):
            raise ValueError("Enter a valid ticker or choose Topic for a search phrase.")
        return row.upper()

    phrase = unicodedata.normalize("NFC", row[len(TOPIC_PREFIX):].strip(" "))
    phrase = re.sub(" +", " ", phrase)
    if not 1 <= len(phrase) <= MAX_TOPIC_CHARS:
        raise ValueError(f"Enter a topic of 1 to {MAX_TOPIC_CHARS} characters.")
    # Combining marks are part of ordinary words in many writing systems.
    for i, char in enumerate(phrase):
        category = unicodedata.category(char)
        if char == " " or category.startswith("L") or category == "Nd":
            continue
        if category.startswith("M") and i and phrase[i - 1] != " ":
            continue
        raise ValueError("A topic must be one line with only letters, digits and spaces.")
    return TOPIC_PREFIX + phrase


def news_rows(rows: Iterable[str]) -> list[str]:
    """Preserve the spelling and order of the first occurrence of each input."""
    unique = {}
    for raw in rows:
        row = news_row(raw)
        unique.setdefault(row.casefold(), row)
    return list(unique.values())


def parse_news_file(data: bytes) -> list[str]:
    # Both scheduled runs and the editor must see the same rows and spelling.
    lines = data.decode("utf-8-sig").replace("\r\n", "\n").split("\n")
    return news_rows(line for line in lines if line.strip(" "))
