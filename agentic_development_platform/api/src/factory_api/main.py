"""App factory. Run with: uvicorn factory_api.main:app --port 8100"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI

from factory_api.api.routers.core import intake_router, router
from factory_api.core.config import Settings, get_settings
from factory_api.db.session import make_session_factory
from factory_api.services.platform import Platform
from factory_api.services.registry import build_adapters
from factory_api.services.seed import seed_demo


def create_app(settings: Settings | None = None) -> FastAPI:
    s = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
        p = Platform(s, build_adapters(s), make_session_factory(s.database_url))
        if s.mode == "demo":
            seed_demo(p)
        app.state.platform = p
        yield

    app = FastAPI(title="Agentic Development Platform API", version="0.1.0", lifespan=lifespan)
    app.state.settings = s
    app.include_router(router)
    app.include_router(intake_router)

    @app.get("/health")
    def health():
        return {"status": "ok", "mode": s.mode, "agents": s.enabled_agents}

    return app


app = create_app()
