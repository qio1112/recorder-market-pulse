import re

EXPLICIT_RECORD_REQUEST = re.compile(
    r"\b(?:my|saved|stored|recorder)\s+(?:records?|notes?)\b|"
    r"\b(?:search|find|check|review|retrieve|use|get|from)\b.{0,30}\b(?:records?|recorder)\b",
    re.IGNORECASE,
)
PERSONAL_REFERENCE = re.compile(r"\b(?:i|me|my|mine|we|our|ours)\b", re.IGNORECASE)
PERSONAL_RECORD_TOPIC = re.compile(
    r"\b(?:trades?|traded|transactions?|portfolio|positions?|holdings?|activity|"
    r"decisions?|journal|history|notes?|plans?|goals?|opinions?|preferences?|"
    r"strategy|performance|risk tolerance|bought|purchased|sold)\b",
    re.IGNORECASE,
)


def record_search_requested(messages) -> bool:
    latest_user_message = next(
        (message.content for message in reversed(messages) if message.role == "user"),
        "",
    )
    if EXPLICIT_RECORD_REQUEST.search(latest_user_message):
        return True
    return bool(
        PERSONAL_REFERENCE.search(latest_user_message)
        and PERSONAL_RECORD_TOPIC.search(latest_user_message)
    )
