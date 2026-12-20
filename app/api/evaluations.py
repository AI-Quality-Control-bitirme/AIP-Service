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
from app.companies.errors import CompanyConfigError
from app.companies.profile import CompanyProfile

router = APIRouter(prefix="/evaluations", tags=["evaluations"])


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
