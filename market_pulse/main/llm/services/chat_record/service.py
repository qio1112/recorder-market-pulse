import logging
import re
from collections import Counter

from main.llm.providers import NoLlmProviderAvailable
from main.llm.runtime.contracts import Context
from main.llm.runtime.generation import Runtime

from ..labels import normalize_labels
from .config import CONFIG
from .prompts import CHAT_RECORD_PROMPT, METADATA_PROMPT
from .schemas import ChatMessage, Metadata, Output, Request

log = logging.getLogger("uvicorn.error")


def model_transcript(messages: list[ChatMessage]) -> str:
    text = "\n\n".join(f"{m.role.upper()}: {m.content.strip()}" for m in messages)
    if len(text) > CONFIG.transcript_chars:
        marker = "\n[Earlier conversation omitted]\n"
        opening = CONFIG.transcript_chars // 4
        text = text[:opening] + marker + text[-(CONFIG.transcript_chars - opening - len(marker)) :]
    return text


def make_draft(metadata: Metadata | Output, body: str) -> Output:
    title = " ".join(metadata.title.split()).rstrip(".!?:; ")
    return Output(title=title, summary=body, labels=normalize_labels(metadata.labels, 5))


def clean_summary(draft: Output) -> Output:
    summary = draft.summary.strip()
    if re.search(r"^(USER|ASSISTANT|SYSTEM):", summary, re.I | re.M):
        raise ValueError("Raw transcript")
    return make_draft(draft, summary)


class ChatRecordService:
    config = CONFIG

    def __init__(self, runtime: Runtime):
        self.runtime = runtime

    async def run(self, request: Request, context: Context) -> Output:
        messages = [m for m in request.messages if m.role != "system" and m.content.strip()]
        if not messages:
            raise ValueError("Empty transcript")

        session = self.runtime.session(self.config, context)
        text = model_transcript(messages)
        counts = Counter(m.role for m in messages)
        if max(counts.values()) > self.config.verbatim_messages_per_role:
            return await session.generate(CHAT_RECORD_PROMPT, text, Output, clean_summary)

        # Only the model input is bounded. Preserve original whitespace, code and links
        # in the record even when a single answer exceeds the model's input window.
        body = "\n\n".join(f"**{m.role.title()}**\n\n{m.content}" for m in messages)
        try:
            metadata = await session.generate(METADATA_PROMPT, text, Metadata)
            return make_draft(metadata, body)
        except (NoLlmProviderAvailable, ValueError) as exc:
            log.warning("Saving chat without generated metadata: %s", type(exc).__name__)
            return Output(title="Saved chat", summary=body)
