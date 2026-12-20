"""FastAPI application for the AI Evaluation Service."""

from fastapi import FastAPI

from app import __version__
from app.agents.rubric import load_rubric
from app.api import evaluations, health
from app.companies import install_companies, load_all_companies


def create_app() -> FastAPI:
    app = FastAPI(
        title="AI Evaluation Service",
        description="Precheck, specialist agents, validation and scoring for recorded hotel reservation calls.",
        version=__version__,
    )
    # Shared draft-0.2 rubric: fail-fast on an invalid default, and the default
    # for load_agent() / agent unit tests when no company is in play. The
    # aggregate endpoint uses the company rubric from app.state.companies.
    app.state.rubric = load_rubric()
    companies = load_all_companies()
    install_companies(companies)
    app.state.companies = companies
    app.include_router(health.router)
    app.include_router(evaluations.router)
    return app


app = create_app()
