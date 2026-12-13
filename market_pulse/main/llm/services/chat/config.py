from main.llm.runtime.contracts import Settings


class ChatSettings(Settings):
    legacy_tokens: int = 5000
    web_calls: int = 2


CONFIG = ChatSettings(
    key="chat",
    mode="agent",
    deadline=220,
    max_tokens=8000,
    turns=5,
    max_calls=3,
    tools=("searxng_web_search", "search_records"),
)
