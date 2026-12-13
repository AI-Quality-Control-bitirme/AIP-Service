"""UC08 draft scoring endpoint."""

from typing import Annotated

from fastapi import APIRouter, Body, Depends, HTTPException, Request

from app.aggregation import (
    AggregateResponse,
    AggregateValidationError,
    aggregate_agent_results,
)
from app.agents.result import AgentResult
from app.agents.rubric import Rubric

router = APIRouter(prefix="/evaluations", tags=["evaluations"])


def get_rubric(request: Request) -> Rubric:
    """Return the versioned rubric validated when the application was created."""
    return request.app.state.rubric


@router.post("/{call_id}/aggregate", response_model=AggregateResponse)
def aggregate_evaluation(
    call_id: str,
    agent_results: Annotated[list[AgentResult], Body(min_length=1)],
    rubric: Annotated[Rubric, Depends(get_rubric)],
) -> AggregateResponse:
    """Validate complete agent results and return a draft score without persistence."""
    try:
        return aggregate_agent_results(call_id, agent_results, rubric)
    except AggregateValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
