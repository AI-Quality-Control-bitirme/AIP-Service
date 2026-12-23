"""One company's agents, rubric and prompts, built from the settings Admin-Backend sends.

Admin-Backend owns the settings (SCRUM-96): the shared agents of the super admin merged with
what the company changed. This module only checks them and gives them the shape the agents use.
"""

from dataclasses import dataclass
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError

from app.agents.precheck.rules import AGENT_KEYS, CALL_TYPES, AgentRules
from app.agents.prompts import PromptTemplate, build_prompt
from app.agents.rubric import AgentRubric, Criterion, Rubric, ScoringRules
from app.companies.errors import CompanyConfigError

CallType = Literal["enquiry", "booking", "date_change", "cancellation", "complaint"]
AgentKey = Literal["communication", "product_knowledge", "sales", "procedure", "problem_resolution"]
ToolName = Literal["get_product", "get_availability", "get_hotel", "get_procedure"]
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
# One path part in braces: the place of the product ID, the hotel ID or the call type.
Endpoint = Annotated[str, StringConstraints(pattern=r"^https?://[^/{}?#@]+(/[^/{}?#]+)*/\{[a-z_]+\}(/[^/{}?#]+)*$")]


class _CriterionSettings(Criterion):
    weight: float = Field(gt=0, allow_inf_nan=False)
    mandatory: bool


class _AgentSettings(BaseModel):
    key: AgentKey
    title: Text
    prompt: Text
    requires_company_data: bool
    criteria: tuple[_CriterionSettings, ...] = Field(min_length=1)
    rules: tuple[Text, ...]
    tools: tuple[ToolName, ...]
    call_types: tuple[CallType, ...] = Field(min_length=1)


class _CompanySettings(BaseModel):
    model_config = ConfigDict(frozen=True)

    config_version: Text
    company_id: Text
    company_name: Text
    tool_endpoints: dict[ToolName, Endpoint]
    agents: tuple[_AgentSettings, ...]


@dataclass(frozen=True)
class CompanyProfile:
    company_id: str
    company_name: str
    tool_endpoints: dict[str, str]
    rubric: Rubric
    rules: AgentRules
    prompts: dict[str, PromptTemplate]
    tools: dict[str, tuple[str, ...]]

    @property
    def config_version(self) -> str:
        return self.rubric.rubric_version

    def agents_for(self, call_type: str) -> tuple[str, ...]:
        if call_type not in CALL_TYPES:
            raise CompanyConfigError(f"unknown call type {call_type!r}; known: {', '.join(CALL_TYPES)}")
        agents = self.rules.select_agents(call_type)
        if not agents:
            raise CompanyConfigError(f"the company has no active agent for call type {call_type!r}")
        return agents


def build_profile(data: dict[str, Any]) -> CompanyProfile:
    try:
        settings = _CompanySettings.model_validate(data)
        if not settings.agents:
            raise CompanyConfigError("the company has no active agent")
        return _profile(settings)
    except ValidationError as exc:
        # Fields only: the values hold prompts.
        problems = "; ".join(
            f"{'.'.join(str(part) for part in error['loc']) or 'settings'}: {error['msg']}"
            for error in exc.errors(include_input=False)
        )
        raise CompanyConfigError(f"invalid settings: {problems}") from None


def _profile(settings: _CompanySettings) -> CompanyProfile:
    # A fixed agent order, so the same settings always give the same result order.
    agents = sorted(settings.agents, key=lambda agent: AGENT_KEYS.index(agent.key))
    criteria = [criterion for agent in agents for criterion in agent.criteria]
    rubric = Rubric(
        rubric_version=settings.config_version,
        scale="0-5",
        agents={
            agent.key: AgentRubric(
                title=agent.title,
                criteria=agent.criteria,
                requires_company_data=agent.requires_company_data,
            )
            for agent in agents
        },
        scoring=ScoringRules(
            weights={criterion.criterion_id: criterion.weight for criterion in criteria},
            mandatory_criteria=tuple(c.criterion_id for c in criteria if c.mandatory),
        ),
    )
    return CompanyProfile(
        company_id=settings.company_id,
        company_name=settings.company_name,
        tool_endpoints=dict(settings.tool_endpoints),
        rubric=rubric,
        rules=AgentRules(
            rules_version=settings.config_version,
            agents_by_call_type={
                call_type: tuple(agent.key for agent in agents if call_type in agent.call_types)
                for call_type in CALL_TYPES
            },
        ),
        prompts={agent.key: build_prompt(agent.key, agent.prompt, agent.rules) for agent in agents},
        tools={agent.key: agent.tools for agent in agents},
    )
