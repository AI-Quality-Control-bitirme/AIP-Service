"""UC08 draft scoring endpoint, scoped to the call's company."""

from collections.abc import Awaitable, Callable
from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Security
from fastapi.security import APIKeyHeader
from pydantic import BaseModel, Field

from app.api.auth import TOKEN_HEADER
from app.aggregation import (
    AggregateResponse,
    AggregateValidationError,
    aggregate_agent_results,
)
from app.agents.result import AgentResult
from app.agents.rubric import Rubric
from app.agents.transcript import Transcript
from app.companies import (
    CompanyConfigError,
    CompanyProfile,
    SettingsUnavailableError,
    UnknownCompanyError,
    fetch_profile,
)
from app.companies.profile import CallType
from app.config import get_settings
from app.evaluation import RateLimitWaits, evaluate_call
from app.llm.factory import build_llm_client

# The middleware in auth.py does the check. This only adds the header to the API documentation.
_documented_token = Security(APIKeyHeader(name=TOKEN_HEADER, auto_error=False))
waits = RateLimitWaits()
router = APIRouter(prefix="/evaluations", tags=["evaluations"], dependencies=[_documented_token])


class EvaluateBody(BaseModel):
    """Admin → AIP: transcript plus the company that owns the call."""

    company_id: str = Field(min_length=1)
    correlation_id: str | None = None
    product_id: str | None = Field(default=None, min_length=1, max_length=32)
    # The day of the call, for dates the customer does not say in full.
    call_date: date | None = None
    # The type a person selected, when the AI could not find it (UC06).
    call_type: CallType | None = None
    transcript: Transcript


class AggregateBody(BaseModel):
    """Admin → AIP contract: company_id selects the profile; call_type selects agents."""

    company_id: str = Field(min_length=1)
    call_type: str = Field(min_length=1)
    agent_results: list[AgentResult] = Field(min_length=1)


ProfileLoader = Callable[[str], Awaitable[CompanyProfile]]


def get_profile_loader() -> ProfileLoader:
    async def load(company_id: str) -> CompanyProfile:
        return await fetch_profile(get_settings(), company_id)

    return load


async def load_company_profile(company_id: str, loader: ProfileLoader) -> CompanyProfile:
    try:
        return await loader(company_id)
    except UnknownCompanyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except CompanyConfigError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except SettingsUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


async def get_evaluation_profile(
    body: AggregateBody, loader: Annotated[ProfileLoader, Depends(get_profile_loader)]
) -> tuple[Rubric, tuple[str, ...]]:
    """Rubric and agent roster for this company and call type. No default company."""
    profile = await load_company_profile(body.company_id, loader)
    try:
        return profile.rubric, profile.agents_for(body.call_type)
    except CompanyConfigError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/{call_id}")
async def evaluate_uploaded_call(
    call_id: str,
    body: EvaluateBody,
    loader: Annotated[ProfileLoader, Depends(get_profile_loader)],
) -> dict:
    """Score one transcribed call with the company's agents and the company's catalog data."""
    settings = get_settings()
    if settings.llm_provider != "gemini":
        raise HTTPException(
            status_code=503,
            detail="LLM_PROVIDER=gemini and GEMINI_API_KEY are required for a real evaluation",
        )
    profile = await load_company_profile(body.company_id, loader)
    try:
        with waits.track(call_id) as report:
            llm = build_llm_client(settings)
            llm.on_rate_limit_wait = report
            return await evaluate_call(
                call_id=call_id,
                profile=profile,
                transcript=body.transcript,
                llm=llm,
                settings=settings,
                correlation_id=body.correlation_id,
                product_id=body.product_id.upper() if body.product_id else None,
                call_date=body.call_date,
                call_type=body.call_type,
            )
    except CompanyConfigError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.get("/{call_id}/progress")
def get_progress(call_id: str) -> dict:
    """Whether a running evaluation waits for the rate limit of the LLM provider."""
    retry_in_s = waits.retry_in_s(call_id)
    return {"waiting_for_llm_limit": retry_in_s is not None, "retry_in_s": retry_in_s}


@router.post("/{call_id}/aggregate", response_model=AggregateResponse)
def aggregate_evaluation(
    call_id: str,
    body: AggregateBody,
    profile: Annotated[tuple[Rubric, tuple[str, ...]], Depends(get_evaluation_profile)],
) -> AggregateResponse:
    """Score the agents selected for this company and call type. Unselected agents are not required."""
    rubric, selected_agents = profile
    try:
        return aggregate_agent_results(
            call_id, body.agent_results, rubric, selected_agents=selected_agents
        )
    except AggregateValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
