"""FastAPI application for the AI Evaluation Service."""

from collections.abc import Callable

from fastapi import FastAPI

from app import __version__
from app.api import evaluations, health
from app.api.auth import service_token_check
from app.config import Settings, get_settings


def create_app(load_settings: Callable[[], Settings] = get_settings) -> FastAPI:
    app = FastAPI(
        title="AI Evaluation Service",
        description="Precheck, specialist agents, final check, validation and scoring for recorded customer service calls.",
        version=__version__,
    )
    app.middleware("http")(service_token_check(load_settings))
    app.include_router(health.router)
    app.include_router(evaluations.router)
    return app


app = create_app()
