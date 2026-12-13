"""Recorder LLM service routes."""

import asyncio
import json
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse

from main.llm.providers import NoLlmProviderAvailable
from main.llm.registry import Registry
from main.llm.runtime.routing import UnknownModel, models
from main.llm.schemas import (
    ChatRecordDraft,
    ChatRecordRequest,
    ChatRequest,
    ChatResponse,
    LlmHealthResponse,
    ProviderHealth,
    RecordLabelsOutput,
    RecordLabelsRequest,
)
from main.llm.security import AuthContext, require_llm_auth
from main.llm.services.health.schemas import Request as ProbeRequest
from main.utils.logger_utils import setup_logging

router = APIRouter(prefix="/llm", tags=["llm"])
logger = setup_logging("llm_api")


def get_workflow_service(request: Request) -> Registry:
    return request.app.state.llm


@router.post("/chat", response_model=ChatResponse, response_model_by_alias=True)
async def chat(
    payload: ChatRequest,
    auth: AuthContext = Depends(require_llm_auth),
    service: Registry = Depends(get_workflow_service),
):
    try:
        return await service.run("chat", payload, auth)
    except UnknownModel as exc:
        raise HTTPException(400, "Unknown model") from exc
    except NoLlmProviderAvailable as exc:
        logger.warning("LLM chat request failed: %s", exc)
        raise HTTPException(status_code=503, detail="No LLM connection") from exc
    except Exception as exc:
        logger.error("LLM chat request failed: error_type=%s", type(exc).__name__)
        raise HTTPException(status_code=500, detail="LLM chat failed") from exc


@router.post("/record-labels", response_model=RecordLabelsOutput)
async def record_labels(
    payload: RecordLabelsRequest,
    _auth: AuthContext = Depends(require_llm_auth),
    service: Registry = Depends(get_workflow_service),
):
    try:
        return await service.run("record_labels", payload, _auth)
    except NoLlmProviderAvailable as exc:
        raise HTTPException(status_code=503, detail="No LLM connection") from exc
    except Exception as exc:
        logger.error("Record-label request failed: error_type=%s", type(exc).__name__)
        raise HTTPException(status_code=500, detail="Record-label generation failed") from exc


@router.post("/chat-record", response_model=ChatRecordDraft)
async def chat_record(
    payload: ChatRecordRequest,
    _auth: AuthContext = Depends(require_llm_auth),
    service: Registry = Depends(get_workflow_service),
):
    try:
        return await service.run("chat_record", payload, _auth)
    except NoLlmProviderAvailable as exc:
        raise HTTPException(status_code=503, detail="No LLM connection") from exc
    except Exception as exc:
        logger.error("Chat-record request failed: error_type=%s", type(exc).__name__)
        raise HTTPException(status_code=500, detail="Chat-record generation failed") from exc


@router.get("/health", response_model=LlmHealthResponse)
async def llm_health(
    model: str = "all",
    service: Registry = Depends(get_workflow_service),
    auth: AuthContext = Depends(require_llm_auth),
):
    probe = ProbeRequest(model=None if model == "all" else model)
    try:
        return await service.run("health", probe, auth)
    except UnknownModel as exc:
        raise HTTPException(400, "Unknown model") from exc
    except TimeoutError:
        # A stalled event loop can reach the registry deadline before collection resumes.
        logger.warning("LLM health check exceeded the service deadline")
        providers = service.selection(probe) if probe.model else service.runtime.providers
        return LlmHealthResponse(
            available=False,
            providers=[
                ProviderHealth(provider=p.name, model=p.model, available=False, detail="TimeoutError")
                for p in providers
            ],
        )


@router.get("/models")
async def llm_models(
    service: Registry = Depends(get_workflow_service), auth: AuthContext = Depends(require_llm_auth)
):
    return await models(service.runtime.providers)


@router.get("/usage")
def usage(
    period: Literal["1", "7", "30", "month"] = "month",
    service: Registry = Depends(get_workflow_service),
    auth: AuthContext = Depends(require_llm_auth),
):
    return service.runtime.usage.report(period)


@router.post("/chat/stream")
async def stream_chat(
    payload: ChatRequest,
    auth: AuthContext = Depends(require_llm_auth),
    service: Registry = Depends(get_workflow_service),
):
    try:
        service.selection(payload)
    except UnknownModel as exc:
        raise HTTPException(400, "Unknown model") from exc

    async def events():
        queue = asyncio.Queue(maxsize=64)

        async def produce():
            try:
                response = await service.run("chat", payload, auth, emit=queue.put)
                await queue.put({"type": "done", **response.model_dump(by_alias=True)})
            except Exception as exc:
                logger.warning("Chat stream failed: %s", type(exc).__name__)
                await queue.put(
                    {
                        "type": "error",
                        "message": "Could not finish this reply. Retry or choose another model.",
                    }
                )

        task = asyncio.create_task(produce())
        try:
            while True:
                try:
                    event = await asyncio.wait_for(queue.get(), 3)
                except asyncio.TimeoutError:
                    yield b"\n"
                    continue
                yield (json.dumps(event, ensure_ascii=False) + "\n").encode()
                if event["type"] in {"done", "error"}:
                    break
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    return StreamingResponse(
        events(),
        media_type="application/x-ndjson",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )
