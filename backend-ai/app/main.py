from __future__ import annotations

import os

from dotenv import load_dotenv
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.auth_routes import router as auth_router
from app.api.expert import router as expert_router
from app.api.public import router as public_router
from app.api.staff import router as staff_router
from app.api.v1 import router
from app.core import errors
from app.core.auth import AuthProvider, UnconfiguredAuthProvider
from app.core.config import Settings
from app.core.ratelimit import RateLimiter
from app.core.staff_auth import StaffAuth
from app.nexus.client import NexusClient
from app.repositories.base import CaseRepository, InMemoryCaseRepository
from app.services.analysis_port import Analyzer, NotImplementedAnalyzer
from app.services.media_store import FileMediaStore, MediaStore

load_dotenv()


def _int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return default


def create_app(settings: Settings | None = None, repo: CaseRepository | None = None,
               auth_provider: AuthProvider | None = None, *, analyzer: Analyzer | None = None,
               media: MediaStore | None = None, staff_auth: StaffAuth | None = None,
               nexus: NexusClient | None = None) -> FastAPI:
    """Dependency-injected factory: teammates pass their own repo, analyzer and auth provider."""
    settings = settings or Settings.from_env()
    app = FastAPI(title="CROPDESK Backend/AI", version="0.1.0")
    app.state.settings = settings
    app.state.repo = repo or InMemoryCaseRepository()  # dev-only default
    staff = staff_auth or StaffAuth.from_env()
    app.state.staff_auth = staff
    app.state.auth_provider = auth_provider or (staff if staff.enabled else UnconfiguredAuthProvider())
    app.state.media = media or FileMediaStore.from_env()
    app.state.analyzer = analyzer or NotImplementedAnalyzer()
    app.state.nexus = nexus or NexusClient(settings)
    if analyzer is None and os.environ.get("ANALYZER", "").lower() == "pipeline":
        from app.pipeline.analyzer import build_pipeline_analyzer
        app.state.analyzer = build_pipeline_analyzer(
            app.state.nexus, os.environ.get("USAGE_LOG_PATH", "var/usage.jsonl"),
            compact_prompts=os.environ.get("COMPACT_PROMPTS", "") == "1")
    app.state.limiters = {
        "login": RateLimiter(5, 300),
        "submit": RateLimiter(_int("PUBLIC_SUBMIT_LIMIT_PER_HOUR", 30), 3600),
        "audio": RateLimiter(_int("PUBLIC_AUDIO_LIMIT_PER_HOUR", 60), 3600),
    }
    app.add_middleware(CORSMiddleware, allow_origins=list(settings.cors_origins),
                       allow_methods=["GET", "POST"], allow_headers=["*"])
    errors.install(app)
    for r in (router, expert_router, staff_router, auth_router, public_router):
        app.include_router(r)
    return app


app = create_app()
