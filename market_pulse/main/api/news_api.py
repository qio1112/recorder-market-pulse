"""Market news API routes."""

from fastapi import APIRouter, Depends, HTTPException

from main.api.llm_api import get_workflow_service
from main.llm.providers import NoLlmProviderAvailable
from main.llm.registry import Registry
from main.llm.runtime.usage import NewsBudgetExceeded
from main.llm.schemas import StockNewsRequest, StockNewsResponse
from main.llm.security import AuthContext, require_llm_auth
from main.llm.services.stock_news.service import tracked_symbols
from main.llm.tools.web_search import SearchUnavailable
from main.utils.logger_utils import setup_logging

router = APIRouter(prefix="/news", tags=["news"])
logger = setup_logging("news_api")


@router.get("/symbols")
def news_symbols(_auth: AuthContext = Depends(require_llm_auth)) -> list[str]:
    return tracked_symbols()


@router.post("/stock-summary", response_model=StockNewsResponse)
async def stock_news_summary(
    payload: StockNewsRequest,
    _auth: AuthContext = Depends(require_llm_auth),
    service: Registry = Depends(get_workflow_service),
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
        result = await service.run("stock_news", payload, _auth)
        logger.info(
            "Finished stock news summary API request: summary_count=%s",
            len(result.summaries),
        )
        return result
    except NewsBudgetExceeded as exc:
        logger.warning("Insufficient monthly OpenAI news budget")
        raise HTTPException(status_code=402, detail="Insufficient monthly OpenAI news budget") from exc
    except SearchUnavailable as exc:
        logger.warning("Stock-news search failed: error_type=%s", type(exc).__name__)
        raise HTTPException(status_code=503, detail="News search unavailable") from exc
    except NoLlmProviderAvailable as exc:
        raise HTTPException(status_code=503, detail="No LLM connection") from exc
    except Exception as exc:  # pragma: no cover - surface runtime errors to clients
        logger.error("Stock-news summary failed: error_type=%s", type(exc).__name__)
        raise HTTPException(status_code=500, detail="Stock-news summary failed") from exc
