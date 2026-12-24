"""Main FastAPI Application Entry Point."""

import asyncio
from contextlib import asynccontextmanager
import os
# Protect against OpenBLAS memory allocation abort in high-memory environments (Docker/Ollama)
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
os.environ.setdefault("OMP_NUM_THREADS", "1")
os.environ.setdefault("MKL_NUM_THREADS", "1")

from fastapi import FastAPI, HTTPException, Response
from fastapi.middleware.cors import CORSMiddleware
from backend.core.config import settings
from backend.core.metrics import get_metrics_payload, CONTENT_TYPE_LATEST
from backend.core.telemetry import (
    TracingMiddleware,
    aclose_faithfulness_tasks,
    shutdown_telemetry,
)
from backend.core.exceptions import (
    AppException,
    app_exception_handler,
    http_exception_handler,
    generic_exception_handler,
)
from backend.api.v1.health import router as health_router
from backend.api.v1.auth import router as auth_router
from backend.api.v1.admin_config import router as admin_config_router
from backend.api.v1.monitoring import router as monitoring_router
from backend.api.v1.knowledge import router as knowledge_router
from backend.api.v1.mock import hr_router, erp_router, oa_router
from backend.api.v1.approval import router as approval_router
from backend.api.v1.tickets import router as tickets_router
from backend.api.v1.chat import router as chat_router
from backend.api.v1.chat_ws import router as chat_ws_router
from backend.api.v1.tasks import router as tasks_router
from backend.api.v1.workflow import router as workflow_router
from backend.api.v1.feedback import router as feedback_router


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Warms up core singleton engines and gracefully closes shared async pools on shutdown."""
    import logging
    from backend.core.context_window import aclose_background_summaries
    from backend.core.http_pool import aclose_all_http_clients
    from backend.core.llm import aclose_semantic_cache_tasks
    from backend.core.redis import aclose_redis_pool
    from backend.core.telemetry_store import backfill_historical_telemetry, flush_telemetry_queue
    from backend.db.session import SessionLocal, is_testing_mode
    from backend.graph.checkpointer import aclose_checkpointer_tasks
    from backend.rag import vector_store as vector_store_module
    from backend.rag.retriever import get_hybrid_retriever

    def _startup_backfill() -> None:
        if is_testing_mode():
            return
        try:
            with SessionLocal() as db:
                backfill_historical_telemetry(db)
        except Exception as exc:
            logging.getLogger(__name__).warning("[Lifespan] Telemetry historical backfill skipped: %s", exc)

    warmup_task = asyncio.create_task(asyncio.to_thread(get_hybrid_retriever))
    backfill_task = asyncio.create_task(asyncio.to_thread(_startup_backfill))
    try:
        yield
    finally:
        for bg_task in (warmup_task, backfill_task):
            if not bg_task.done():
                bg_task.cancel()
                try:
                    await bg_task
                except BaseException:
                    pass
        await aclose_faithfulness_tasks()
        await aclose_background_summaries()
        await aclose_semantic_cache_tasks()
        await aclose_checkpointer_tasks()
        await aclose_all_http_clients()
        await aclose_redis_pool()
        aclose_qdrant = getattr(vector_store_module, "aclose_qdrant_client", None)
        if callable(aclose_qdrant):
            await aclose_qdrant()
        await asyncio.to_thread(flush_telemetry_queue, 1.5)
        await asyncio.to_thread(shutdown_telemetry)


app = FastAPI(
    title=settings.PROJECT_NAME,
    version=settings.VERSION,
    openapi_url=f"{settings.API_V1_STR}/openapi.json",
    lifespan=lifespan,
)

# Exception Handlers
app.add_exception_handler(AppException, app_exception_handler)
app.add_exception_handler(HTTPException, http_exception_handler)
app.add_exception_handler(Exception, generic_exception_handler)

# Set CORS middleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
# Distributed Tracing Middleware (X-Trace-ID & OTel Root Span)
app.add_middleware(TracingMiddleware)

# Include Routers
app.include_router(health_router, prefix=settings.API_V1_STR, tags=["Health"])
app.include_router(auth_router, prefix=f"{settings.API_V1_STR}/auth", tags=["Auth & RBAC"])
app.include_router(admin_config_router, prefix=f"{settings.API_V1_STR}/admin/config", tags=["Admin Control Plane"])
app.include_router(monitoring_router, prefix=f"{settings.API_V1_STR}/admin/monitoring", tags=["Admin Control Plane"])
app.include_router(knowledge_router, prefix=f"{settings.API_V1_STR}/knowledge", tags=["Knowledge Base"])

# Enterprise Mock System Routers
app.include_router(hr_router, prefix=f"{settings.API_V1_STR}/mock/hr", tags=["HR Mock System"])
app.include_router(erp_router, prefix=f"{settings.API_V1_STR}/mock/erp", tags=["ERP Mock System"])
app.include_router(oa_router, prefix=f"{settings.API_V1_STR}/mock/oa", tags=["OA Mock System"])

# Human-in-the-loop, Tickets, Abort, WebSocket & Celery Task Routers
app.include_router(approval_router, prefix=f"{settings.API_V1_STR}/approval", tags=["Human-in-the-Loop Approval"])
app.include_router(tickets_router, prefix=f"{settings.API_V1_STR}/tickets", tags=["Service Tickets"])
app.include_router(chat_router, prefix=f"{settings.API_V1_STR}/chat", tags=["Chat Control & Abort"])
app.include_router(chat_ws_router, prefix=settings.API_V1_STR, tags=["WebSocket Chat"])
app.include_router(tasks_router, prefix=f"{settings.API_V1_STR}/tasks", tags=["Async Tasks"])
app.include_router(workflow_router, prefix=f"{settings.API_V1_STR}/webhook", tags=["Webhook & Workflows"])
app.include_router(feedback_router, prefix=f"{settings.API_V1_STR}/chat", tags=["Human Feedback & DPO"])


@app.get("/metrics", tags=["Monitoring & Telemetry"])
async def metrics() -> Response:
    """Prometheus Scrape Endpoint exposing production system & LLM metrics."""
    return Response(
        content=get_metrics_payload(),
        media_type=CONTENT_TYPE_LATEST,
    )


@app.get("/")
async def root():
    return {
        "message": f"Welcome to {settings.PROJECT_NAME}",
        "docs": "/docs",
        "health": f"{settings.API_V1_STR}/health"
    }
