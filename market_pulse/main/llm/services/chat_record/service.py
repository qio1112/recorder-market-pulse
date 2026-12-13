import re

from main.llm.runtime.contracts import Context
from main.llm.runtime.generation import Runtime

from ..labels import normalize_labels
from .config import CONFIG
from .prompts import CHAT_RECORD_PROMPT
from .schemas import Output, Request


def transcript(request: Request) -> str:
    text = "\n\n".join(
        f"{m.role.upper()}: {m.content.strip()}"
        for m in request.messages
        if m.role != "system" and m.content.strip()
    )
    if not text:
        raise ValueError("Empty transcript")
    if len(text) > CONFIG.transcript_chars:
        marker = "\n[Earlier conversation omitted]\n"
        opening = CONFIG.transcript_chars // 4
        text = text[:opening] + marker + text[-(CONFIG.transcript_chars - opening - len(marker)) :]
    return text


def clean(draft: Output) -> Output:
    title = " ".join(draft.title.split()).rstrip(".!?:; ")
    summary = draft.summary.strip()
    if re.search(r"^(USER|ASSISTANT|SYSTEM):", summary, re.I | re.M):
        raise ValueError("Raw transcript")
    return Output(title=title, summary=summary, labels=normalize_labels(draft.labels, 5))


class ChatRecordService:
    config = CONFIG

    def __init__(self, runtime: Runtime):
        self.runtime = runtime

    async def run(self, request: Request, context: Context) -> Output:
        return await self.runtime.session(self.config, context).generate(
            CHAT_RECORD_PROMPT, transcript(request), Output, clean
        )
