"""Load one hotel company's agent roster and rubric from disk.

Layout (versioned by the files in the directory, not by a global rubric):

    config/companies/<company_id>/agent_rules.json
    config/companies/<company_id>/rubric/rubric.json

agent_rules.json points at the rubric with a relative path. Admin sends company_id;
this loader does not fall back to another company or to app/agents/rubric.json.
"""

import re
from dataclasses import dataclass
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.agents.rubric import Rubric, load_rubric
from app.companies.errors import CompanyConfigError, MissingRulesError, UnknownCompanyError

COMPANIES_DIR = Path(__file__).resolve().parents[2] / "config" / "companies"
_COMPANY_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,80}")


class AgentRulesFile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    company_id: str
    company_name: str = Field(min_length=1)
    rules_version: str = Field(min_length=1)
    rubric: str = Field(min_length=1)
    call_types: dict[str, list[str]] = Field(min_length=1)

    @field_validator("call_types")
    @classmethod
    def _call_types(cls, value: dict[str, list[str]]) -> dict[str, list[str]]:
        cleaned: dict[str, list[str]] = {}
        for call_type, agents in value.items():
            name = call_type.strip()
            if not name:
                raise ValueError("call type name is empty")
            if not agents:
                raise ValueError(f"call type {name!r} selects no agents")
            if len(agents) != len(set(agents)):
                raise ValueError(f"call type {name!r} lists an agent twice")
            if any(not agent.strip() for agent in agents):
                raise ValueError(f"call type {name!r} has an empty agent key")
            cleaned[name] = list(agents)
        return cleaned


@dataclass(frozen=True)
class CompanyProfile:
    company_id: str
    company_name: str
    rules_version: str
    rubric: Rubric
    call_types: dict[str, tuple[str, ...]]

    def agents_for(self, call_type: str) -> tuple[str, ...]:
        try:
            return self.call_types[call_type]
        except KeyError as exc:
            known = ", ".join(sorted(self.call_types))
            raise CompanyConfigError(
                f"unknown call type {call_type!r} for company {self.company_id!r}; known: {known}"
            ) from exc


def load_company(company_id: str, root: Path = COMPANIES_DIR) -> CompanyProfile:
    """Load the profile for company_id. Unknown ids and missing rules raise."""
    company_dir = _company_dir(company_id, root)
    rules_path = company_dir / "agent_rules.json"
    if not rules_path.is_file():
        raise MissingRulesError(f"missing rules file for company {company_id!r}")
    try:
        rules = AgentRulesFile.model_validate_json(rules_path.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise CompanyConfigError(f"invalid rules file for company {company_id!r}: {exc}") from exc
    if rules.company_id != company_id:
        raise CompanyConfigError(
            f"rules file company_id {rules.company_id!r} does not match directory {company_id!r}"
        )
    rubric_path = _rubric_path(company_dir, rules.rubric, company_id)
    try:
        rubric = load_rubric(rubric_path)
    except (OSError, ValueError) as exc:
        raise CompanyConfigError(f"invalid rubric for company {company_id!r}: {exc}") from exc
    call_types: dict[str, tuple[str, ...]] = {}
    for call_type, agents in rules.call_types.items():
        unknown = [agent for agent in agents if agent not in rubric.agents]
        if unknown:
            raise CompanyConfigError(
                f"company {company_id!r} call type {call_type!r} selects unknown agent {unknown[0]!r}"
            )
        call_types[call_type] = tuple(agents)
    return CompanyProfile(
        company_id=company_id,
        company_name=rules.company_name,
        rules_version=rules.rules_version,
        rubric=rubric,
        call_types=call_types,
    )


def _company_dir(company_id: str, root: Path) -> Path:
    if not isinstance(company_id, str) or not _COMPANY_ID.fullmatch(company_id):
        raise UnknownCompanyError(f"unknown company_id {company_id!r}")
    root_resolved = root.resolve()
    company_dir = (root_resolved / company_id).resolve()
    if not company_dir.is_relative_to(root_resolved) or not company_dir.is_dir():
        raise UnknownCompanyError(f"unknown company_id {company_id!r}")
    return company_dir


def _rubric_path(company_dir: Path, relative: str, company_id: str) -> Path:
    if relative.startswith(("/", "\\")) or ".." in Path(relative).parts:
        raise CompanyConfigError(f"rubric path for company {company_id!r} must stay inside the company directory")
    path = (company_dir / relative).resolve()
    if not path.is_relative_to(company_dir.resolve()) or not path.is_file():
        raise CompanyConfigError(f"missing rubric file for company {company_id!r}")
    return path
