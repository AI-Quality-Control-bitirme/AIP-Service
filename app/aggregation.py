"""UC08 stub: validate specialist results and compute a weighted draft score."""

from collections.abc import Sequence

from pydantic import BaseModel, ConfigDict

from app.agents.result import AgentResult, CriterionResult
from app.agents.rubric import Rubric


class AggregateValidationError(ValueError):
    """The submitted agent results cannot be scored as one complete evaluation."""


class CriterionInfo(BaseModel):
    agent: str
    criterion_id: str
    name: str


class CriterionContribution(CriterionInfo):
    score: int | None
    weight: float
    contribution: float | None


class ValidationFlag(BaseModel):
    agent: str
    criterion_id: str
    issues: tuple[str, ...]


class AgentEcho(BaseModel):
    """Validated agent data returned to the Panel; raw model text is intentionally omitted."""

    agent: str
    criteria: tuple[CriterionResult, ...]
    rubric_version: str
    prompt_version: str
    provider: str
    model: str
    input_tokens: int
    output_tokens: int
    flagged_criteria: tuple[str, ...]


MISSING_AGENT_ISSUE = "no result from this agent"
MISSING_AGENT_REASON = "Ajan geçerli bir sonuç üretmedi; değerlendirilemedi."


def _not_assessed(agent: str, rubric: Rubric) -> AgentResult:
    """Stands in for a selected agent without a result: no score, and an analyst must look at it."""
    return AgentResult(
        agent=agent,
        criteria=tuple(
            CriterionResult(
                criterion_id=criterion_id, score=None, reason=MISSING_AGENT_REASON, evidence_segment_ids=(),
                issues=(MISSING_AGENT_ISSUE,),
            )
            for criterion_id in rubric.agents[agent].criterion_ids
        ),
        rubric_version=rubric.rubric_version,
        prompt_version="none",
        provider="none",
        model="none",
        input_tokens=0,
        output_tokens=0,
        raw_text="",
    )


class AggregateResponse(BaseModel):
    model_config = ConfigDict(frozen=True)

    call_id: str
    overall_score: float | None
    coverage: float
    criterion_contributions: tuple[CriterionContribution, ...]
    coverage_gaps: tuple[CriterionInfo, ...]
    missing_mandatory_criteria: tuple[CriterionInfo, ...]
    validation_flags: tuple[ValidationFlag, ...]
    review_required: bool
    rubric_version: str
    agents: tuple[AgentEcho, ...]


def aggregate_agent_results(
    call_id: str,
    agent_results: Sequence[AgentResult],
    rubric: Rubric,
    selected_agents: Sequence[str] | None = None,
) -> AggregateResponse:
    """Score the agents selected for this company and call type.

    When selected_agents is omitted, every agent in the rubric is required. That
    keeps the UC08 fixture tests stable. The evaluation endpoint always passes the
    company selection, so a call does not need results for agents the company left out.

    Null scores are non-assessed: they create a coverage gap and are excluded from
    both the weighted numerator and denominator. Flagged criteria also require review.
    A selected agent without a result is flagged and not assessed; the other results stay.
    """
    if not call_id.strip():
        raise AggregateValidationError("call_id must not be empty")
    if not agent_results:
        raise AggregateValidationError("at least one agent result is required")

    results_by_agent: dict[str, AgentResult] = {}
    for result in agent_results:
        if result.agent in results_by_agent:
            raise AggregateValidationError(f"duplicate result for agent {result.agent!r}")
        if result.agent not in rubric.agents:
            raise AggregateValidationError(f"unknown agent {result.agent!r} for rubric")
        if result.rubric_version != rubric.rubric_version:
            raise AggregateValidationError(
                f"agent {result.agent!r} uses rubric {result.rubric_version!r}; "
                f"expected {rubric.rubric_version!r}"
            )
        results_by_agent[result.agent] = result

    if selected_agents is None:
        selected_list = list(rubric.agents)
    else:
        selected_list = list(selected_agents)
        if not selected_list:
            raise AggregateValidationError("no agents selected for this call")
        if len(selected_list) != len(set(selected_list)):
            raise AggregateValidationError("duplicate selected agent")
        unknown_selected = [name for name in selected_list if name not in rubric.agents]
        if unknown_selected:
            raise AggregateValidationError(
                f"selected agent {unknown_selected[0]!r} is not in the company rubric"
            )

    expected_agents = set(selected_list)
    supplied_agents = set(results_by_agent)
    unexpected = sorted(supplied_agents - expected_agents)
    if unexpected:
        raise AggregateValidationError(f"unexpected agent results: {', '.join(unexpected)}")
    for agent_name in expected_agents - supplied_agents:
        results_by_agent[agent_name] = _not_assessed(agent_name, rubric)

    normalized: list[tuple[str, AgentResult, dict[str, CriterionResult]]] = []
    for agent_name in selected_list:
        agent_rubric = rubric.agents[agent_name]
        result = results_by_agent[agent_name]
        by_id: dict[str, CriterionResult] = {}
        for criterion in result.criteria:
            if criterion.criterion_id in by_id:
                raise AggregateValidationError(
                    f"duplicate criterion {criterion.criterion_id!r} for agent {agent_name!r}"
                )
            by_id[criterion.criterion_id] = criterion

        expected_ids = set(agent_rubric.criterion_ids)
        supplied_ids = set(by_id)
        missing_ids = sorted(expected_ids - supplied_ids)
        extra_ids = sorted(supplied_ids - expected_ids)
        if missing_ids or extra_ids:
            raise AggregateValidationError(
                f"incomplete criteria for agent {agent_name!r}: "
                f"missing={missing_ids}, unknown={extra_ids}"
            )
        normalized.append((agent_name, result, by_id))

    assessed_weight = sum(
        rubric.scoring.weights[criterion_id]
        for _, _, criteria in normalized
        for criterion_id, criterion in criteria.items()
        if criterion.score is not None
    )
    total_weight = sum(
        rubric.scoring.weights[criterion_id]
        for _, _, criteria in normalized
        for criterion_id in criteria
    )
    coverage = round(100.0 * assessed_weight / total_weight, 2)

    contributions: list[CriterionContribution] = []
    coverage_gaps: list[CriterionInfo] = []
    missing_mandatory: list[CriterionInfo] = []
    flags: list[ValidationFlag] = []
    weighted_score = 0.0

    for agent_name, _, criteria in normalized:
        for criterion in rubric.agents[agent_name].criteria:
            result = criteria[criterion.criterion_id]
            weight = rubric.scoring.weights[criterion.criterion_id]
            info = CriterionInfo(
                agent=agent_name,
                criterion_id=criterion.criterion_id,
                name=criterion.name,
            )
            if result.score is None:
                coverage_gaps.append(info)
                if criterion.criterion_id in rubric.scoring.mandatory_criteria:
                    missing_mandatory.append(info)
            if result.issues:
                flags.append(
                    ValidationFlag(
                        agent=agent_name,
                        criterion_id=result.criterion_id,
                        issues=result.issues,
                    )
                )

            contribution = None
            if result.score is not None and assessed_weight:
                raw = 100.0 * weight * result.score / 5.0 / assessed_weight
                contribution = round(raw, 2)
                weighted_score += weight * result.score / 5.0
            contributions.append(
                CriterionContribution(
                    **info.model_dump(),
                    score=result.score,
                    weight=weight,
                    contribution=contribution,
                )
            )

    overall_score = round(100.0 * weighted_score / assessed_weight, 2) if assessed_weight else None
    echoes = tuple(
        AgentEcho(
            agent=result.agent,
            criteria=result.criteria,
            rubric_version=result.rubric_version,
            prompt_version=result.prompt_version,
            provider=result.provider,
            model=result.model,
            input_tokens=result.input_tokens,
            output_tokens=result.output_tokens,
            flagged_criteria=result.flagged_criteria,
        )
        for _, result, _ in normalized
    )
    return AggregateResponse(
        call_id=call_id,
        overall_score=overall_score,
        coverage=coverage,
        criterion_contributions=tuple(contributions),
        coverage_gaps=tuple(coverage_gaps),
        missing_mandatory_criteria=tuple(missing_mandatory),
        validation_flags=tuple(flags),
        review_required=bool(missing_mandatory or flags),
        rubric_version=rubric.rubric_version,
        agents=echoes,
    )
