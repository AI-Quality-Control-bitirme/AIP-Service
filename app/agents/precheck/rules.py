"""Company rules: which specialist agents run for each call type.

The keys are fixed here and checked when the file is loaded. They are not checked
against rubric.json: a rule may name an agent whose rubric does not exist yet.
"""

from pathlib import Path

from pydantic import BaseModel, ConfigDict, model_validator

CALL_TYPES: tuple[str, ...] = ("enquiry", "booking", "date_change", "cancellation", "complaint")
AGENT_KEYS: tuple[str, ...] = (
    "communication",
    "product_knowledge",
    "sales",
    "procedure",
    "problem_resolution",
)

RULES_FILE = Path(__file__).parent.parent / "rules" / "agent_rules.json"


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
            # Null call type selects no agents (Can, 2026-12-10, provisional): see docs/superpowers/specs/2026-12-10-precheck-tool-calling-design.md
            return ()
        return self.agents_by_call_type[call_type]


def load_rules(path: Path = RULES_FILE) -> AgentRules:
    return AgentRules.model_validate_json(path.read_text(encoding="utf-8"))
