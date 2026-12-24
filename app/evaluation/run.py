"""Run precheck, the selected specialist agents and aggregation for one call."""

import logging
from datetime import date

from app.agents import AgentContext, SpecialistAgent, Transcript
from app.agents.errors import AgentError, AgentOutputError, PrecheckOutputError
from app.agents.precheck import Precheck
from app.agents.precheck.spelling import apply_corrections
from app.aggregation import AggregateResponse, aggregate_agent_results
from app.companies import CompanyProfile
from app.config import Settings
from app.llm.client import LLMClient
from app.llm.errors import LLMError
from app.tools.ota_data import HttpOtaData

logger = logging.getLogger("app.evaluation")

# Lookups that a criterion is scored against. Precheck makes these calls; the
# specialist agent then judges the transcript with that company data.
CRITERION_TOOLS: dict[str, tuple[str, ...]] = {
    "COM1": ("get_hotel", "get_product"),
    "PK1": ("get_product", "get_availability"),
    "PK2": ("get_product", "get_hotel"),
    "PRC1": ("get_procedure",),
    "PRC2": ("get_procedure",),
    "PRC3": ("get_procedure",),
    "SAL1": ("get_product", "get_availability"),
    "SAL2": ("get_product", "get_availability"),
    "RES1": ("get_procedure",),
    "RES2": ("get_procedure",),
}


def _precheck_trace(checked, tool_calls: list[dict]) -> dict:
    return {
        "agent": "precheck",
        "system_prompt": checked.system_prompt,
        "user_prompt": checked.user_prompt,
        "response": checked.raw_text,
        "provider": checked.provider,
        "model": checked.model,
        "tool_calls": tool_calls,
        "conversation": list(checked.conversation),
    }


def _agent_trace(result, tools: tuple[str, ...] | list[str], tool_calls: list[dict]) -> dict:
    wanted = set(tools)
    return {
        "agent": result.agent,
        "system_prompt": result.system_prompt,
        "user_prompt": result.user_prompt,
        "response": result.raw_text,
        "provider": result.provider,
        "model": result.model,
        "tool_calls": [item for item in tool_calls if item.get("tool") in wanted],
        "available_tools": list(tools),
        "conversation": [],
    }


def _tools_for_criterion(criterion_id: str, tool_calls: list[dict]) -> list[dict]:
    wanted = CRITERION_TOOLS.get(criterion_id, ())
    return [item for item in tool_calls if item.get("tool") in wanted]


async def evaluate_call(
    *,
    call_id: str,
    profile: CompanyProfile,
    transcript: Transcript,
    llm: LLMClient,
    settings: Settings,
    correlation_id: str | None = None,
    call_date: date | None = None,
    product_id: str | None = None,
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
            transcript, call_date=call_date, correlation_id=correlation_id, product_id=product_id
        )
    except (PrecheckOutputError, LLMError, AgentError) as exc:
        raise RuntimeError(f"precheck failed: {exc}") from exc

    transcript = apply_corrections(transcript, checked.transcript_corrections)
    ivr = set(checked.ivr_segment_ids)
    live = tuple(s for s in transcript.segments if s.segment_id not in ivr)
    tool_calls = [record.model_dump(mode="json") for record in checked.tool_calls]
    corrections = [item.model_dump(mode="json") for item in checked.transcript_corrections]
    traces = [_precheck_trace(checked, tool_calls)]
    if not live:
        return {
            "config_version": profile.config_version, "customer_errors": [],
            "call_id": call_id, "call_type": None, "ivr_segment_ids": list(checked.ivr_segment_ids),
            "overall_score": None, "review_required": True, "agents": [],
            "tool_calls": tool_calls,
            "transcript_corrections": corrections,
            "agent_traces": traces,
        }
    transcript = Transcript(call_id=transcript.call_id, segments=live)
    call_type = checked.call_type or "enquiry"
    selected = profile.agents_for(call_type)
    context = AgentContext.from_precheck(checked)
    results = []
    failed: list[str] = []
    for agent_name in selected:
        agent = SpecialistAgent(agent_name, profile.rubric, profile.prompts[agent_name], llm)
        tools = profile.tools[agent_name]
        needs_context = tools or profile.rubric.agents[agent_name].requires_company_data
        try:
            result = await agent.evaluate(
                transcript, context.limited_to(tools) if needs_context else None, checked.customer_errors
            )
            results.append(result)
            traces.append(_agent_trace(result, tools, tool_calls))
        except (AgentOutputError, LLMError) as exc:
            # One failing agent does not throw away the others. Aggregation marks it as not assessed.
            failed.append(agent_name)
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
        "review_required": scored.review_required or bool(failed),
        # Agents that gave no answer. The score is computed without them, so a person must know.
        "failed_agents": failed,
        "customer_errors": [error.model_dump(mode="json") for error in checked.customer_errors],
        "tool_calls": tool_calls,
        "transcript_corrections": corrections,
        "agent_traces": traces,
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
                        "tools_used": _tools_for_criterion(criterion.criterion_id, tool_calls),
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
