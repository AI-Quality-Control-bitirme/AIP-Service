"""Versioned rubric: the criteria each agent evaluates. The prompt is built from it."""

from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, model_validator

RUBRIC_PATH = Path(__file__).parent / "rubric.json"


class Criterion(BaseModel):
    model_config = ConfigDict(frozen=True)

    criterion_id: str = Field(pattern=r"^[A-Z]{2,4}\d+$")
    name: str = Field(min_length=1)
    definition: str = Field(min_length=1)
    example_fail: str


class AgentRubric(BaseModel):
    model_config = ConfigDict(frozen=True)

    title: str
    criteria: tuple[Criterion, ...] = Field(min_length=1)
    # The agent judges statements against company data. Without a context it is not run,
    # and without any usable lookup its criteria are null without an LLM call (SCRUM-84).
    requires_company_data: bool = False

    @model_validator(mode="after")
    def _unique_criterion_ids(self) -> "AgentRubric":
        seen: set[str] = set()
        for criterion in self.criteria:
            if criterion.criterion_id in seen:
                raise ValueError(f"duplicate criterion_id: {criterion.criterion_id}")
            seen.add(criterion.criterion_id)
        return self

    @property
    def criterion_ids(self) -> tuple[str, ...]:
        return tuple(c.criterion_id for c in self.criteria)


class Rubric(BaseModel):
    model_config = ConfigDict(frozen=True)

    rubric_version: str = Field(min_length=1)
    scale: str
    agents: dict[str, AgentRubric]


def load_rubric(path: Path = RUBRIC_PATH) -> Rubric:
    return Rubric.model_validate_json(path.read_text(encoding="utf-8"))
