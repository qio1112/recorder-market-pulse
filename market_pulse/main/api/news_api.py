"""Market news API routes."""

from fastapi import APIRouter, Depends, HTTPException

from main.api.llm_api import get_workflow_service
from main.llm.providers import NoLlmProviderAvailable
from main.llm.schemas import StockNewsRequest, StockNewsResponse
from main.llm.security import AuthContext, require_llm_auth
from main.llm.workflows import LlmWorkflowService
from main.utils.logger_utils import setup_logging

router = APIRouter(prefix="/news", tags=["news"])
logger = setup_logging("news_api")


@router.post("/stock-summary", response_model=StockNewsResponse)
async def stock_news_summary(
    payload: StockNewsRequest,
    _auth: AuthContext = Depends(require_llm_auth),
    service: LlmWorkflowService = Depends(get_workflow_service),
):
    try:
        symbol_count = len(payload.symbols) if payload.symbols else 0
        logger.info(
            "Received stock news summary API request: symbols=%s default_symbols=%s max_news_per_symbol=%s max_workers=%s",
            symbol_count,
            payload.symbols is None,
            payload.max_news_per_symbol,
            payload.max_workers,
        )
        result = await service.summarize_stock_news(payload)
        logger.info(
            "Finished stock news summary API request: summary_count=%s",
            len(result.summaries),
        )
        return result
    except NoLlmProviderAvailable as exc:
        raise HTTPException(status_code=503, detail="No LLM connection") from exc
    except Exception as exc:  # pragma: no cover - surface runtime errors to clients
        logger.exception("Stock-news summary failed: error_type=%s", type(exc).__name__)
        raise HTTPException(status_code=500, detail="Stock-news summary failed") from exc
