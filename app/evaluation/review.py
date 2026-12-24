"""Why a draft must be checked by a person before it is published (SoW UC06 and UC08).

A reason is a code with the agent, criterion or tools it is about. The panel turns it into a
text, and Admin-Backend removes the reasons of a criterion that a person scored.
"""

from collections.abc import Sequence
from typing import Any

from app.agents.context import AgentContext
from app.aggregation import AggregateResponse
from app.companies import CompanyProfile

TOOL_ORDER = ("get_product", "get_availability", "get_hotel", "get_procedure")


def missing_company_data(context: AgentContext, profile: CompanyProfile, selected: Sequence[str]) -> list[str]:
    """The tools of the selected agents that gave no data. A tool without an address is a choice of
    the company, not a problem of this call."""
    missing = {lookup.tool for lookup in context.lookups if lookup.status == "failed"}
    if not context.company_data.products:
        missing.add("get_product")  # no product of the call is in the catalog, so nothing was looked up
    used = {tool for agent in selected for tool in profile.tools[agent]}
    return [tool for tool in TOOL_ORDER if tool in missing & used and tool in profile.tool_endpoints]


def review_reasons(scored: AggregateResponse, failed_agents: Sequence[str], missing_tools: list[str]) -> list[dict[str, Any]]:
    """One reason per agent without a result and per criterion: the criteria of that agent are not repeated."""
    names = {item.criterion_id: item.name for item in scored.criterion_contributions}
    reasons: list[dict[str, Any]] = [{"code": "agent_without_result", "agent": agent} for agent in failed_agents]
    criteria = {
        **{(item.agent, item.criterion_id): "mandatory_not_assessed" for item in scored.missing_mandatory_criteria},
        **{(item.agent, item.criterion_id): "invalid_result" for item in scored.validation_flags},
    }
    reasons += [
        {"code": code, "agent": agent, "criterion_id": criterion_id, "criterion_name": names[criterion_id]}
        for (agent, criterion_id), code in criteria.items()
        if agent not in failed_agents
    ]
    if missing_tools:
        reasons.append({"code": "company_data_missing", "tools": missing_tools})
    return reasons
