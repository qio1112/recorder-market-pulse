from main.llm.runtime.contracts import Context
from main.llm.runtime.generation import Runtime

from ..labels import normalize_labels
from .config import CONFIG
from .prompts import RECORD_LABEL_PROMPT
from .schemas import Output, Request


class RecordLabelsService:
    config = CONFIG

    def __init__(self, runtime: Runtime):
        self.runtime = runtime

    async def run(self, request: Request, context: Context) -> Output:
        text = (
            f"Return no more than {request.max_labels} labels.\n\n"
            f"Title:\n{request.title}\n\nContent:\n{request.content[: self.config.content_chars]}"
        )
        result = await self.runtime.session(self.config, context).generate(
            RECORD_LABEL_PROMPT, text, Output
        )
        return Output(labels=normalize_labels(result.labels, request.max_labels))
