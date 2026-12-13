import re

GENERIC_LABELS = {
    "RECORD",
    "NOTE",
    "CONTENT",
    "SUMMARY",
    "USER",
    "CHAT",
    "DISCUSSION",
    "THE",
    "AND",
    "FOR",
    "WITH",
    "FROM",
    "THIS",
    "THAT",
    "ABOUT",
    "INTO",
    "ARE",
    "WAS",
    "WERE",
    "HAS",
    "HAVE",
    "WILL",
    "CAN",
    "COULD",
    "SHOULD",
    "WOULD",
    "WHAT",
    "WHEN",
    "WHERE",
    "WHICH",
    "THEIR",
    "THERE",
    "THESE",
    "THOSE",
    "USING",
    "USED",
    "CREATE",
    "GENERATE",
    "OUTPUT",
    "TITLE",
    "LABEL",
    "LABELS",
}


def normalize_labels(labels: list[str], limit: int) -> list[str]:
    normalized: list[str] = []
    for label in labels:
        value = re.sub(r"[^A-Z0-9]+", "_", str(label).upper()).strip("_")
        if not value or len(value) > 30 or value in GENERIC_LABELS or value in normalized:
            continue
        normalized.append(value)
        if len(normalized) >= limit:
            break
    return normalized
