import asyncio
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI

from main.api.llm_api import router as llm_router
from main.api.logging_config import configure_uvicorn_logging
from main.api.news_api import router as news_router
from main.api.option_api import router as option_router
from main.api.qdrant_api import router as qdrant_router
from main.api.stock_api import router as stock_router
from main.api.symbol_api import router as symbol_router
from main.llm.qdrant_embeddings import QdrantResources
from main.llm.registry import build_registry
from main.llm.tools.record_search import QdrantRecordSearch


@asynccontextmanager
async def lifespan(app: FastAPI):
    resources = app.state.qdrant = QdrantResources()
    app.state.llm = build_registry(QdrantRecordSearch(resources))
    warmup = None
    if os.getenv("MARKET_PULSE_WARM_EMBEDDINGS", "").lower() in {"true", "1", "yes"}:
        warmup = asyncio.create_task(asyncio.to_thread(resources.warm_up))
    try:
        yield
    finally:
        if warmup:
            await warmup
        await app.state.llm.close()
        resources.close()


configure_uvicorn_logging()
app = FastAPI(title="Market Pulse API", version="1.0.0", lifespan=lifespan)

app.include_router(stock_router)
app.include_router(symbol_router)
app.include_router(qdrant_router)
app.include_router(option_router)
app.include_router(news_router)
app.include_router(llm_router)
