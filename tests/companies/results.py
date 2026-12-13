"""Build a complete, fully scored result set for one company's selected agents."""

from app.agents.result import AgentResult, CriterionResult
from app.companies.profile import CompanyProfile


def complete_results(profile: CompanyProfile, call_type: str) -> list[AgentResult]:
    results: list[AgentResult] = []
    for agent_name in profile.agents_for(call_type):
        section = profile.rubric.agents[agent_name]
        criteria = tuple(
            CriterionResult(
                criterion_id=criterion.criterion_id,
                score=5,
                reason="Met in this call.",
                evidence_segment_ids=("S1",),
            )
            for criterion in section.criteria
        )
        results.append(
            AgentResult(
                agent=agent_name,
                criteria=criteria,
                rubric_version=profile.rubric.rubric_version,
                prompt_version=f"{agent_name}@test",
                provider="fake",
                model="fixture",
                input_tokens=1,
                output_tokens=1,
                raw_text="{}",
            )
        )
    return results
