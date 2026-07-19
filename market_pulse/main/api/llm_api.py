"""LangChain agent API routes."""

from functools import lru_cache

from fastapi import APIRouter, Depends, HTTPException

from main.llm.providers import NoLlmProviderAvailable
from main.llm.schemas import (
    ChatRecordDraft,
    ChatRecordRequest,
    ChatRequest,
    ChatResponse,
    LlmHealthResponse,
    RecordLabelsOutput,
    RecordLabelsRequest,
)
from main.llm.security import AuthContext, require_llm_auth
from main.llm.tools import QdrantRecordSearch
from main.llm.workflows import LlmWorkflowService, check_provider_health
from main.utils.logger_utils import setup_logging

router = APIRouter(prefix="/llm", tags=["llm"])
logger = setup_logging("llm_api")


@lru_cache(maxsize=1)
def get_workflow_service() -> LlmWorkflowService:
    from main.api.qdrant_api import _get_clients

    qdrant, embed_model = _get_clients()
    return LlmWorkflowService(record_search=QdrantRecordSearch(qdrant, embed_model))


@router.post("/chat", response_model=ChatResponse, response_model_by_alias=True)
async def chat(
    payload: ChatRequest,
    auth: AuthContext = Depends(require_llm_auth),
    service: LlmWorkflowService = Depends(get_workflow_service),
):
    try:
        return await service.chat(payload, auth)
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
    service: LlmWorkflowService = Depends(get_workflow_service),
):
    try:
        return await service.generate_labels(payload)
    except NoLlmProviderAvailable as exc:
        raise HTTPException(status_code=503, detail="No LLM connection") from exc
    except Exception as exc:
        logger.error("Record-label request failed: error_type=%s", type(exc).__name__)
        raise HTTPException(status_code=500, detail="Record-label generation failed") from exc


@router.post("/chat-record", response_model=ChatRecordDraft)
async def chat_record(
    payload: ChatRecordRequest,
    _auth: AuthContext = Depends(require_llm_auth),
    service: LlmWorkflowService = Depends(get_workflow_service),
):
    try:
        return await service.create_chat_record_draft(payload)
    except NoLlmProviderAvailable as exc:
        raise HTTPException(status_code=503, detail="No LLM connection") from exc
    except Exception as exc:
        logger.error("Chat-record request failed: error_type=%s", type(exc).__name__)
        raise HTTPException(status_code=500, detail="Chat-record generation failed") from exc


@router.get("/health", response_model=LlmHealthResponse)
async def llm_health():
    return await check_provider_health()
