"""Agent-selection keys and JSON shape shared with SCRUM-76 (precheck).

Company agent_rules.json files use the same fields as
app/agents/rules/agent_rules.json (rules_version, call_types,
agents_by_call_type). This module holds that validator until precheck lands.

TODO(SCRUM-76): replace CALL_TYPES, AGENT_KEYS and AgentRules with
`from app.agents.precheck.rules import CALL_TYPES, AGENT_KEYS, AgentRules`
so there is one implementation. Keep company JSON on this shape so the files
compose when that PR merges.

When this copy goes, import AgentRules from precheck into companies — never
the other way. `app.agents` must not import `app.companies` or
`app.evaluation`. The composition root (create_app / the job runner) resolves
the company and passes `profile.rules` into `build_precheck`.
"""

from pydantic import BaseModel, ConfigDict, model_validator

CALL_TYPES: tuple[str, ...] = ("enquiry", "booking", "date_change", "cancellation", "complaint")
AGENT_KEYS: tuple[str, ...] = (
    "communication",
    "product_knowledge",
    "sales",
    "procedure",
    "problem_resolution",
)


class AgentRules(BaseModel):
    model_config = ConfigDict(frozen=True)

    rules_version: str
    agents_by_call_type: dict[str, tuple[str, ...]]

    @model_validator(mode="after")
    def _check_keys(self) -> "AgentRules":
        unknown_types = sorted(set(self.agents_by_call_type) - set(CALL_TYPES))
        if unknown_types:
            raise ValueError(f"unknown call types: {', '.join(unknown_types)}")
        missing = [ct for ct in CALL_TYPES if ct not in self.agents_by_call_type]
        if missing:
            raise ValueError(f"missing call types: {', '.join(missing)}")
        for call_type, agents in self.agents_by_call_type.items():
            unknown = sorted(set(agents) - set(AGENT_KEYS))
            if unknown:
                raise ValueError(f"unknown agent keys for {call_type}: {', '.join(unknown)}")
            if len(set(agents)) != len(agents):
                raise ValueError(f"duplicate agent keys for {call_type}")
        return self

    def select_agents(self, call_type: str | None) -> tuple[str, ...]:
        if call_type is None:
            return ()
        return self.agents_by_call_type[call_type]
