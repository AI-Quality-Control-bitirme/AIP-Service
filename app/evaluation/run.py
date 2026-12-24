"""Run precheck, the selected specialist agents in parallel, a final check and aggregation."""

import asyncio
import logging
from datetime import date

from app.agents import AgentContext, SpecialistAgent, Transcript
from app.agents.errors import AgentError, AgentOutputError, PrecheckOutputError
from app.agents.final_check import AGENT as FINAL_CHECK, FinalCheckAgent
from app.agents.precheck import Precheck
from app.agents.precheck.spelling import apply_corrections
from app.agents.result import AgentResult
from app.aggregation import AggregateResponse, aggregate_agent_results
from app.companies import CompanyProfile
from app.config import Settings
from app.evaluation.review import missing_company_data, review_reasons
from app.llm.client import LLMClient
from app.llm.errors import LLMError
from app.tools.catalog import HttpCatalogData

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


def _final_check_trace(checked) -> dict:
    return {
        "agent": FINAL_CHECK,
        "system_prompt": checked.system_prompt,
        "user_prompt": checked.user_prompt,
        "response": checked.raw_text,
        "provider": checked.provider,
        "model": checked.model,
        "tool_calls": [],
        "available_tools": [],
        "conversation": [],
        "changed_agents": list(checked.changed_agents),
    }


def _company_rules(profile: CompanyProfile, results: list[AgentResult]) -> str:
    sections = []
    for result in results:
        rules = profile.prompts.get(result.agent)
        if rules is not None and rules.company_rules:
            sections.append(f"## Rules: {result.agent}\n{rules.company_rules}")
    return "\n\n".join(sections)


def _tools_for_criterion(criterion_id: str, tool_calls: list[dict]) -> list[dict]:
    wanted = CRITERION_TOOLS.get(criterion_id, ())
    return [item for item in tool_calls if item.get("tool") in wanted]


async def _run_specialist(
    agent_name: str,
    *,
    profile: CompanyProfile,
    llm: LLMClient,
    transcript: Transcript,
    context: AgentContext,
    customer_errors,
    correlation_id: str | None,
) -> tuple[str, AgentResult | None]:
    agent = SpecialistAgent(agent_name, profile.rubric, profile.prompts[agent_name], llm)
    tools = profile.tools[agent_name]
    needs_context = tools or profile.rubric.agents[agent_name].requires_company_data
    try:
        result = await agent.evaluate(
            transcript, context.limited_to(tools) if needs_context else None, customer_errors
        )
        return agent_name, result
    except (AgentOutputError, LLMError) as exc:
        # One failing agent does not throw away the others. Aggregation marks it as not assessed.
        logger.warning(
            "agent gave no result agent=%s correlation_id=%s reason=%s: %s",
            agent_name, correlation_id, type(exc).__name__, exc,
        )
        return agent_name, None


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
    call_type: str | None = None,
) -> dict:
    """Uses one profile from start to end, so an edit made during the run cannot mix two versions."""
    catalog = HttpCatalogData(
        profile.tool_endpoints,
        company_name=profile.company_name,
        private_hosts=settings.allowed_private_hosts,
        timeout_s=settings.tool_timeout_s,
    )
    precheck = Precheck(llm, catalog, profile.rules, max_tool_rounds=settings.precheck_max_tool_rounds)
    try:
        checked = await precheck.run(
            transcript, call_date=call_date, correlation_id=correlation_id, product_id=product_id,
            call_type=call_type,
        )
    except (PrecheckOutputError, LLMError, AgentError) as exc:
        raise RuntimeError(f"precheck failed: {exc}") from exc

    transcript = apply_corrections(transcript, checked.transcript_corrections)
    ivr = set(checked.ivr_segment_ids)
    live = tuple(s for s in transcript.segments if s.segment_id not in ivr)
    tool_calls = [record.model_dump(mode="json") for record in checked.tool_calls]
    corrections = [item.model_dump(mode="json") for item in checked.transcript_corrections]
    traces = [_precheck_trace(checked, tool_calls)]
    if not live or checked.call_type is None:
        # Not an error: the draft has no score, and no specialist agent runs.
        return {
            "config_version": profile.config_version, "customer_errors": [],
            "call_id": call_id, "call_type": None, "detected_call_type": checked.detected_call_type,
            "ivr_segment_ids": list(checked.ivr_segment_ids),
            "overall_score": None, "coverage": None, "review_required": True,
            "review_reasons": [{"code": "call_type_not_identified" if live else "only_announcements"}],
            "failed_agents": [], "agents": [],
            "tool_calls": tool_calls,
            "transcript_corrections": corrections,
            "agent_traces": traces,
        }
    transcript = Transcript(call_id=transcript.call_id, segments=live)
    call_type = checked.call_type
    selected = profile.agents_for(call_type)
    context = AgentContext.from_precheck(checked)
    outcomes = await asyncio.gather(*[
        _run_specialist(
            agent_name,
            profile=profile,
            llm=llm,
            transcript=transcript,
            context=context,
            customer_errors=checked.customer_errors,
            correlation_id=correlation_id,
        )
        for agent_name in selected
    ])
    results: list[AgentResult] = []
    failed: list[str] = []
    by_name = {name: result for name, result in outcomes}
    for agent_name in selected:
        result = by_name[agent_name]
        if result is None:
            failed.append(agent_name)
            continue
        results.append(result)
        traces.append(_agent_trace(result, profile.tools[agent_name], tool_calls))
    if not results:
        raise RuntimeError(f"no agent gave a result: {', '.join(selected)}")

    try:
        reviewed = await FinalCheckAgent(
            profile.rubric, llm, company_rules=_company_rules(profile, results),
        ).review(
            transcript, results, context, checked.customer_errors
        )
        results = list(reviewed.results)
        traces.append(_final_check_trace(reviewed))
    except (AgentOutputError, LLMError) as exc:
        failed.append(FINAL_CHECK)
        logger.warning(
            "final check gave no result correlation_id=%s reason=%s: %s",
            correlation_id, type(exc).__name__, exc,
        )

    scored: AggregateResponse = aggregate_agent_results(
        call_id, results, profile.rubric, selected_agents=selected
    )
    reasons = review_reasons(scored, failed, missing_company_data(context, profile, selected))
    names = {
        criterion.criterion_id: criterion.name
        for agent in profile.rubric.agents.values()
        for criterion in agent.criteria
    }
    return {
        "call_id": call_id,
        "call_type": call_type,
        "detected_call_type": checked.detected_call_type,
        "config_version": profile.config_version,
        "ivr_segment_ids": list(checked.ivr_segment_ids),
        "overall_score": scored.overall_score,
        "coverage": scored.coverage,
        "review_required": bool(reasons),
        "review_reasons": reasons,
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
