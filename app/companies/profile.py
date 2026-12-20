"""Load one hotel company's agent roster and rubric from disk.

Layout (versioned by the files in the directory, not by a global rubric):

    config/companies/<company_id>/agent_rules.json
    config/companies/<company_id>/rubric/rubric.json

agent_rules.json uses the same shape as app/agents/rules/agent_rules.json
(call_types + agents_by_call_type) plus company_id, company_name and a relative
rubric path. Admin sends company_id; this loader does not fall back to another
company or to app/agents/rubric.json.
"""

import re
from dataclasses import dataclass
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from app.agents.rubric import Rubric, load_rubric
from app.companies.errors import CompanyConfigError, MissingRulesError, UnknownCompanyError
from app.companies.rules import CALL_TYPES, AgentRules

COMPANIES_DIR = Path(__file__).resolve().parents[2] / "config" / "companies"
_COMPANY_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,80}")


class CompanyRulesFile(BaseModel):
    """Per-company wrapper around the shared AgentRules JSON shape."""

    model_config = ConfigDict(extra="forbid")

    company_id: str
    company_name: str = Field(min_length=1)
    rules_version: str = Field(min_length=1)
    rubric: str = Field(min_length=1)
    call_types: tuple[str, ...]
    agents_by_call_type: dict[str, tuple[str, ...]] = Field(min_length=1)

    @field_validator("call_types")
    @classmethod
    def _listed_call_types(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if value != CALL_TYPES:
            raise ValueError(f"call_types must be {list(CALL_TYPES)}")
        return value


@dataclass(frozen=True)
class CompanyProfile:
    company_id: str
    company_name: str
    rubric: Rubric
    rules: AgentRules

    @property
    def rules_version(self) -> str:
        return self.rules.rules_version

    def agents_for(self, call_type: str) -> tuple[str, ...]:
        if call_type not in self.rules.agents_by_call_type:
            known = ", ".join(sorted(self.rules.agents_by_call_type))
            raise CompanyConfigError(
                f"unknown call type {call_type!r} for company {self.company_id!r}; known: {known}"
            )
        return self.rules.select_agents(call_type)


_installed: dict[str, CompanyProfile] | None = None


def load_company(company_id: str, root: Path = COMPANIES_DIR) -> CompanyProfile:
    """Load the profile for company_id. Unknown ids and missing rules raise."""
    company_dir = _company_dir(company_id, root)
    rules_path = company_dir / "agent_rules.json"
    if not rules_path.is_file():
        raise MissingRulesError(f"missing rules file for company {company_id!r}")
    try:
        raw = CompanyRulesFile.model_validate_json(rules_path.read_text(encoding="utf-8"))
        rules = AgentRules(
            rules_version=raw.rules_version,
            agents_by_call_type=raw.agents_by_call_type,
        )
    except (ValueError, ValidationError) as exc:
        raise CompanyConfigError(f"invalid rules file for company {company_id!r}: {exc}") from exc
    if raw.company_id != company_id:
        raise CompanyConfigError(
            f"rules file company_id {raw.company_id!r} does not match directory {company_id!r}"
        )
    rubric_path = _rubric_path(company_dir, raw.rubric, company_id)
    try:
        rubric = load_rubric(rubric_path)
    except (OSError, ValueError) as exc:
        raise CompanyConfigError(f"invalid rubric for company {company_id!r}: {exc}") from exc
    for call_type, agents in rules.agents_by_call_type.items():
        unknown = [agent for agent in agents if agent not in rubric.agents]
        if unknown:
            raise CompanyConfigError(
                f"company {company_id!r} call type {call_type!r} selects unknown agent {unknown[0]!r}"
            )
    return CompanyProfile(
        company_id=company_id,
        company_name=raw.company_name,
        rubric=rubric,
        rules=rules,
    )


def install_companies(profiles: dict[str, CompanyProfile]) -> None:
    """Remember the start-up profiles. Runners read these instead of disk."""
    global _installed
    _installed = profiles


def installed_companies() -> dict[str, CompanyProfile]:
    """Profiles validated at start-up, or a one-time load if the app is not up."""
    global _installed
    if _installed is None:
        _installed = load_all_companies()
    return _installed


def get_company(company_id: str) -> CompanyProfile:
    """Look up a start-up profile. Unknown ids do not fall back to another hotel."""
    profile = installed_companies().get(company_id)
    if profile is None:
        raise UnknownCompanyError(f"unknown company_id {company_id!r}")
    return profile


def load_all_companies(root: Path = COMPANIES_DIR) -> dict[str, CompanyProfile]:
    """Load every company profile. An invalid or empty directory fails start-up."""
    if not root.is_dir():
        raise CompanyConfigError(f"missing companies directory {root}")
    profiles: dict[str, CompanyProfile] = {}
    for path in sorted(root.iterdir()):
        if not path.is_dir() or path.name.startswith("."):
            continue
        profiles[path.name] = load_company(path.name, root=root)
    if not profiles:
        raise CompanyConfigError("no company profiles found")
    return profiles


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
