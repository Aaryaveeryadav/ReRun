"""FastAPI Application Main Entrypoint for ReRun."""
from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from app.api.artifacts import router as artifacts_router
from app.api.memory import router as memory_router
from app.api.stream import router as stream_router
from app.api.tasks import router as tasks_router
from app.api.benchmark import router as benchmark_router
from app.api.settings import router as settings_router
from app.api.uploads import router as uploads_router
from app.core.config import settings
from app.core.logging import logger
from app.execution.engine import sandbox_status
from app.llm.factory import llm_status
from app.database.session import init_db


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Initializes application resources and database tables on startup."""
    logger.info("Initializing ReRun Database Schema...")
    await init_db()

    # A previous run (hot reload, deploy, crash) may have left tasks in a
    # non-terminal state with no live worker; fail them so the UI does not poll
    # forever.
    from app.services.task_service import TaskService
    await TaskService.fail_orphaned_tasks()

    # Fail loudly-but-gracefully on a missing credential: every task would
    # otherwise fail at generation time with a provider error.
    llm = llm_status()
    if not llm["ready"]:
        logger.error(
            f"LLM provider '{llm['provider']}' is not ready: {llm['reason']}"
        )
    else:
        logger.info(f"LLM provider ready: {llm['provider']}")

    logger.info("ReRun Autonomous Coding Agent Platform initialized.")
    yield
    logger.info("Shutting down ReRun Platform.")


app = FastAPI(
    title="ReRun API",
    description="Hierarchical Autonomous Coding Agent with Runtime-Guided Recovery and Sandboxed Execution",
    version="1.0.0",
    lifespan=lifespan,
)

# CORS Middleware configuration
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Include Routers
app.include_router(tasks_router, prefix="/api")
app.include_router(stream_router, prefix="/api")
app.include_router(artifacts_router, prefix="/api")
app.include_router(memory_router, prefix="/api")
app.include_router(uploads_router, prefix="/api")
app.include_router(benchmark_router, prefix="/api")
app.include_router(settings_router, prefix="/api")


@app.get("/health")
async def health_check():
    """System health check endpoint."""
    sandbox = sandbox_status()
    return {
        "status": "healthy",
        "app": settings.APP_NAME,
        "environment": settings.ENVIRONMENT,
        # True only when the sandbox image is actually present and runnable.
        "docker_available": sandbox["docker_available"],
        "sandbox": sandbox,
        "llm": llm_status(),
        "version": "1.0.0",
    }


@app.get("/api")
async def api_root():
    """API metadata and discovery."""
    return {
        "title": "ReRun Autonomous Coding Agent API",
        "endpoints": [
            "POST /api/tasks",
            "GET  /api/tasks",
            "GET  /api/tasks/{id}",
            "POST /api/tasks/{id}/cancel",
            "GET  /api/tasks/{id}/events",
            "WS   /api/ws/tasks/{id}",
            "GET  /api/artifacts/{id}/{filename}",
            "GET  /api/memory",
            "GET  /api/benchmark",
            "GET  /api/settings/provider",
            "PUT  /api/settings/provider",
            "POST /api/settings/provider/test",
            "DELETE /api/settings/provider",
            "GET  /api/memory/{id}",
            "POST /api/memory/{id}/invalidate",
        ]
    }

# Mount frontend build if available
frontend_dist = settings.BASE_DIR / "frontend" / "dist"
if frontend_dist.exists():
    app.mount("/", StaticFiles(directory=str(frontend_dist), html=True), name="frontend")
