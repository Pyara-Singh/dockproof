from contextlib import asynccontextmanager

import structlog
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from dockproof import __version__
from dockproof.coding import CodingAgentService
from dockproof.config import get_settings
from dockproof.database import create_schema, dispose_engine
from dockproof.llm import build_llm_provider
from dockproof.orchestrator import ReviewOrchestrator
from dockproof.releases import register_project
from dockproof.routes import auth, coding, deployments, health, reviews, system, webhooks


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    settings.artifact_dir.mkdir(parents=True, exist_ok=True)
    settings.workspace_dir.mkdir(parents=True, exist_ok=True)
    if settings.app_mode == "hosted":
        if not (settings.web_url.startswith("https://") and settings.github_webhook_secret
                and settings.release_provider == "render" and settings.database_url.startswith("postgresql+")
                and settings.github_oauth_client_id and settings.github_oauth_client_secret
                and settings.allowed_user_ids and settings.reviewer_ids <= settings.allowed_user_ids):
            raise RuntimeError("Hosted mode requires HTTPS, PostgreSQL, signed webhooks and GitHub OAuth")
    else:
        await create_schema()
    await register_project(settings)
    app.state.settings = settings
    app.state.ci_display_cache = {}
    runtime = settings
    if settings.app_mode == "hosted":
        runtime = settings.model_copy(update={"sandbox_backend": "disabled", "github_token": "",
                                              "github_comments_enabled": False})
    app.state.orchestrator = ReviewOrchestrator(runtime)
    if settings.app_mode == "local":
        app.state.coding_agent = CodingAgentService(settings, build_llm_provider(settings))
    yield
    await dispose_engine()


def create_app() -> FastAPI:
    settings = get_settings()
    structlog.configure(
        processors=[
            structlog.processors.TimeStamper(fmt="iso"),
            structlog.processors.add_log_level,
            structlog.processors.JSONRenderer(),
        ]
    )
    app = FastAPI(
        title="DockProof API",
        description="Zero-trust, evidence-driven pull request review API",
        version=__version__,
        lifespan=lifespan,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.include_router(health.router, prefix=settings.api_prefix)
    app.include_router(reviews.router, prefix=settings.api_prefix)
    app.include_router(webhooks.router, prefix=settings.api_prefix)
    app.include_router(auth.router, prefix=settings.api_prefix)
    app.include_router(deployments.router, prefix=settings.api_prefix)
    if settings.app_mode == "local":
        app.include_router(coding.router, prefix=settings.api_prefix)
    app.include_router(system.router, prefix=settings.api_prefix)
    return app


app = create_app()
