"""Run precheck, the selected specialist agents and aggregation for one call."""

from datetime import date

from app.agents import AgentContext, Transcript, load_agent
from app.agents.errors import AgentError, PrecheckOutputError
from app.aggregation import AggregateResponse, aggregate_agent_results
from app.config import Settings
from app.companies.profile import get_company
from app.evaluation.context import build_company_precheck, resolve_company_call
from app.llm.client import LLMClient
from app.llm.errors import LLMError


async def evaluate_call(
    *,
    call_id: str,
    company_id: str,
    transcript: Transcript,
    llm: LLMClient,
    settings: Settings,
    correlation_id: str | None = None,
    call_date: date | None = None,
) -> dict:
    get_company(company_id)
    precheck = build_company_precheck(llm, settings, company_id)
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
            "call_id": call_id, "call_type": None, "ivr_segment_ids": list(checked.ivr_segment_ids),
            "overall_score": None, "review_required": True, "agents": [],
        }
    transcript = Transcript(call_id=transcript.call_id, segments=live)
    call_type = checked.call_type or "enquiry"
    profile = resolve_company_call(company_id, call_type)
    selected = tuple(
        agent for agent in profile.agents_for(call_type) if agent in {"communication", "product_knowledge"}
    )
    if not selected:
        selected = ("communication", "product_knowledge")

    context = AgentContext.from_precheck(checked)
    results = []
    for agent_name in selected:
        agent = load_agent(agent_name, llm, rubric=profile.rubric)
        needs_context = profile.rubric.agents[agent_name].requires_company_data
        results.append(
            await agent.evaluate(transcript, context if needs_context else None)
        )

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
        "ivr_segment_ids": list(checked.ivr_segment_ids),
        "overall_score": scored.overall_score,
        "review_required": scored.review_required,
        "agents": [
            {
                "agent": echo.agent,
                "criteria": [
                    {
                        **criterion.model_dump(),
                        "criterion_name": names.get(criterion.criterion_id),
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
