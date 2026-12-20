"""FastAPI application for the AI Evaluation Service."""

from fastapi import FastAPI

from app import __version__
from app.agents.rubric import load_rubric
from app.api import evaluations, health
from app.companies import load_all_companies


def create_app() -> FastAPI:
    app = FastAPI(
        title="AI Evaluation Service",
        description="Precheck, specialist agents, validation and scoring for recorded hotel reservation calls.",
        version=__version__,
    )
    # Fail fast on an invalid default rubric or company profile, then reuse them.
    app.state.rubric = load_rubric()
    app.state.companies = load_all_companies()
    app.include_router(health.router)
    app.include_router(evaluations.router)
    return app


app = create_app()
