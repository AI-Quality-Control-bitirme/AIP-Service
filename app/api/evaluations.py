"""UC08 draft scoring endpoint, scoped to the call's company."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from app.aggregation import (
    AggregateResponse,
    AggregateValidationError,
    aggregate_agent_results,
)
from app.agents.result import AgentResult
from app.agents.rubric import Rubric
from app.agents.transcript import Transcript
from app.companies.errors import CompanyConfigError, UnknownCompanyError
from app.companies.profile import CompanyProfile
from app.config import get_settings
from app.evaluation.run import evaluate_call
from app.llm.factory import build_llm_client

router = APIRouter(prefix="/evaluations", tags=["evaluations"])


class EvaluateBody(BaseModel):
    """Admin → AIP: transcript plus the company that owns the call."""

    company_id: str = Field(min_length=1)
    correlation_id: str | None = None
    transcript: Transcript


class AggregateBody(BaseModel):
    """Admin → AIP contract: company_id selects the profile; call_type selects agents."""

    company_id: str = Field(min_length=1)
    call_type: str = Field(min_length=1)
    agent_results: list[AgentResult] = Field(min_length=1)


def get_evaluation_profile(
    request: Request, body: AggregateBody
) -> tuple[Rubric, tuple[str, ...]]:
    """Rubric and agent roster for this company and call type. No default company.

    Profiles are the ones validated when the application was created.
    This does not use app.state.rubric (the shared test-default rubric).
    """
    companies: dict[str, CompanyProfile] = request.app.state.companies
    profile = companies.get(body.company_id)
    if profile is None:
        raise HTTPException(status_code=404, detail=f"unknown company_id {body.company_id!r}")
    try:
        selected = profile.agents_for(body.call_type)
    except CompanyConfigError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return profile.rubric, selected


@router.post("/{call_id}")
async def evaluate_uploaded_call(call_id: str, body: EvaluateBody) -> dict:
    """Score one transcribed call with the company's agents and the hotel catalog."""
    settings = get_settings()
    if settings.llm_provider != "gemini":
        raise HTTPException(
            status_code=503,
            detail="LLM_PROVIDER=gemini and GEMINI_API_KEY are required for a real evaluation",
        )
    try:
        return await evaluate_call(
            call_id=call_id,
            company_id=body.company_id,
            transcript=body.transcript,
            llm=build_llm_client(settings),
            settings=settings,
            correlation_id=body.correlation_id,
        )
    except UnknownCompanyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except CompanyConfigError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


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
