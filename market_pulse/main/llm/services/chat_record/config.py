from main.llm.runtime.contracts import Settings


class DraftSettings(Settings):
    transcript_chars: int = 10000


CONFIG = DraftSettings(
    key="chat_record",
    mode="structured",
    deadline=450,
    max_tokens=5000,
)
