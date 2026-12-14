import logging
import time
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from app.config import settings
from app.db.database import init_db
from app.logging_setup import configure_backend_logging
from app.api import videos, subscriptions, profile, playlists
from app.jobs import router as jobs_router

log_path = configure_backend_logging()
logger = logging.getLogger("backend.api")

app = FastAPI(
    title=settings.APP_TITLE,
    version=settings.VERSION
)

# Enable CORS for Vite dev server
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def request_logging_middleware(request: Request, call_next):
    start = time.perf_counter()
    path = request.url.path
    try:
        response = await call_next(request)
    except Exception:
        elapsed_ms = (time.perf_counter() - start) * 1000
        logger.exception("Unhandled error on %s %s (%.1fms)", request.method, path, elapsed_ms)
        raise

    elapsed_ms = (time.perf_counter() - start) * 1000
    is_poll = request.method == "GET" and path.startswith("/api/jobs/")
    if (not is_poll and path.startswith("/api/")) or response.status_code >= 400:
        logger.info("%s %s -> %s (%.1fms)", request.method, path, response.status_code, elapsed_ms)
    return response


@app.on_event("startup")
def on_startup():
    init_db()
    logger.info("Backend started. DB=%s | Log=%s | Model=%s", settings.DB_PATH, log_path, settings.OLLAMA_MODEL)
    print("Database initialized successfully.", flush=True)

@app.get("/")
def root():
    return {
        "message": "YouTube Video Categorizer API is running",
        "version": settings.VERSION,
        "docs": "/docs"
    }

app.include_router(videos.router)
app.include_router(subscriptions.router)
app.include_router(profile.router)
app.include_router(playlists.router)
app.include_router(jobs_router)

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=True)
