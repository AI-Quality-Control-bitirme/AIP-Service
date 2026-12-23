"""Run precheck, the selected specialist agents and aggregation for one call."""

import logging
from datetime import date

from app.agents import AgentContext, SpecialistAgent, Transcript
from app.agents.errors import AgentError, AgentOutputError, PrecheckOutputError
from app.agents.precheck import Precheck
from app.aggregation import AggregateResponse, aggregate_agent_results
from app.companies import CompanyProfile
from app.config import Settings
from app.llm.client import LLMClient
from app.llm.errors import LLMError
from app.tools.ota_data import HttpOtaData

logger = logging.getLogger("app.evaluation")


async def evaluate_call(
    *,
    call_id: str,
    profile: CompanyProfile,
    transcript: Transcript,
    llm: LLMClient,
    settings: Settings,
    correlation_id: str | None = None,
    call_date: date | None = None,
) -> dict:
    """Uses one profile from start to end, so an edit made during the run cannot mix two versions."""
    ota = HttpOtaData(
        profile.tool_endpoints,
        company_name=profile.company_name,
        private_hosts=settings.allowed_private_hosts,
        timeout_s=settings.ota_timeout_s,
    )
    precheck = Precheck(llm, ota, profile.rules, max_tool_rounds=settings.precheck_max_tool_rounds)
    try:
        checked = await precheck.run(
            transcript, call_date=call_date, correlation_id=correlation_id
        )
    except (PrecheckOutputError, LLMError, AgentError) as exc:
        raise RuntimeError(f"precheck failed: {exc}") from exc

    ivr = set(checked.ivr_segment_ids)
    live = tuple(s for s in transcript.segments if s.segment_id not in ivr)
    if not live:
        return {
            "config_version": profile.config_version, "customer_errors": [],
            "call_id": call_id, "call_type": None, "ivr_segment_ids": list(checked.ivr_segment_ids),
            "overall_score": None, "review_required": True, "agents": [],
        }
    transcript = Transcript(call_id=transcript.call_id, segments=live)
    call_type = checked.call_type or "enquiry"
    selected = profile.agents_for(call_type)
    context = AgentContext.from_precheck(checked)
    results = []
    for agent_name in selected:
        agent = SpecialistAgent(agent_name, profile.rubric, profile.prompts[agent_name], llm)
        tools = profile.tools[agent_name]
        needs_context = tools or profile.rubric.agents[agent_name].requires_company_data
        try:
            results.append(await agent.evaluate(
                transcript, context.limited_to(tools) if needs_context else None, checked.customer_errors
            ))
        except (AgentOutputError, LLMError) as exc:
            # One failing agent does not throw away the others. Aggregation marks it as not assessed.
            logger.warning(
                "agent gave no result agent=%s correlation_id=%s reason=%s: %s",
                agent_name, correlation_id, type(exc).__name__, exc,
            )
    if not results:
        raise RuntimeError(f"no agent gave a result: {', '.join(selected)}")

    scored: AggregateResponse = aggregate_agent_results(
        call_id, results, profile.rubric, selected_agents=selected
    )
    names = {
        criterion.criterion_id: criterion.name
        for agent in profile.rubric.agents.values()
        for criterion in agent.criteria
    }
    return {
        "call_id": call_id,
        "call_type": call_type,
        "config_version": profile.config_version,
        "ivr_segment_ids": list(checked.ivr_segment_ids),
        "overall_score": scored.overall_score,
        "review_required": scored.review_required,
        "customer_errors": [error.model_dump(mode="json") for error in checked.customer_errors],
        "agents": [
            {
                "agent": echo.agent,
                "criteria": [
                    {
                        **criterion.model_dump(),
                        "criterion_name": names.get(criterion.criterion_id),
                        "weight": profile.rubric.scoring.weights[criterion.criterion_id],
                        "evidence_segment_ids": list(criterion.evidence_segment_ids),
                        "issues": list(criterion.issues),
                    }
                    for criterion in echo.criteria
                ],
                "rubric_version": echo.rubric_version,
                "prompt_version": echo.prompt_version,
                "provider": echo.provider,
                "model": echo.model,
                "input_tokens": echo.input_tokens,
                "output_tokens": echo.output_tokens,
            }
            for echo in scored.agents
        ],
    }
