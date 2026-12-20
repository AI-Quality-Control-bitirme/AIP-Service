"""Versioned rubric: the criteria each agent evaluates. The prompt is built from it."""

from math import isfinite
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
    # Company product_knowledge sets this true so the flag survives loading.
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


class ScoringRules(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    weights: dict[str, float] = Field(min_length=1)
    # Static for this UC08 stub. SCRUM-76 can replace this with call-type rules.
    mandatory_criteria: tuple[str, ...] = ()

    @model_validator(mode="after")
    def _weights_are_positive_and_finite(self) -> "ScoringRules":
        invalid = [
            criterion_id
            for criterion_id, weight in self.weights.items()
            if not isfinite(weight) or weight <= 0
        ]
        if invalid:
            raise ValueError(f"weights must be positive finite numbers: {sorted(invalid)}")
        if len(self.mandatory_criteria) != len(set(self.mandatory_criteria)):
            raise ValueError("mandatory_criteria must not contain duplicates")
        return self


class Rubric(BaseModel):
    model_config = ConfigDict(frozen=True)

    rubric_version: str = Field(min_length=1)
    scale: str
    agents: dict[str, AgentRubric]
    scoring: ScoringRules

    @model_validator(mode="after")
    def _scoring_matches_criteria(self) -> "Rubric":
        all_ids = [
            criterion.criterion_id
            for agent in self.agents.values()
            for criterion in agent.criteria
        ]
        if len(all_ids) != len(set(all_ids)):
            raise ValueError("criterion IDs must be unique across agents")

        criterion_ids = set(all_ids)
        weight_ids = set(self.scoring.weights)
        missing_weights = criterion_ids - weight_ids
        unknown_weights = weight_ids - criterion_ids
        if missing_weights or unknown_weights:
            raise ValueError(
                "scoring.weights must cover every rubric criterion exactly; "
                f"missing={sorted(missing_weights)}, unknown={sorted(unknown_weights)}"
            )

        unknown_mandatory = set(self.scoring.mandatory_criteria) - criterion_ids
        if unknown_mandatory:
            raise ValueError(
                f"mandatory criteria are not in the rubric: {sorted(unknown_mandatory)}"
            )
        return self


def load_rubric(path: Path = RUBRIC_PATH) -> Rubric:
    return Rubric.model_validate_json(path.read_text(encoding="utf-8"))
