from main.llm.runtime.contracts import Settings


class LabelSettings(Settings):
    content_chars: int = 6000


CONFIG = LabelSettings(
    key="record_labels",
    mode="structured",
    # Three providers and one possible correction, plus time for bookkeeping.
    attempt_timeout=60,
    deadline=250,
    max_tokens=700,
)
