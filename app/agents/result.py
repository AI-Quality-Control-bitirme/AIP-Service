"""What an agent returns: one item per criterion, plus versions, model and usage (UC07, UC08)."""

from pydantic import BaseModel, ConfigDict, Field


class CriterionResult(BaseModel):
    """A flagged criterion never carries a score; `issues` says what was wrong with it."""

    model_config = ConfigDict(frozen=True)

    criterion_id: str
    score: int | None = Field(ge=0, le=5)
    reason: str
    evidence_segment_ids: tuple[str, ...]
    issues: tuple[str, ...] = ()

    @property
    def flagged(self) -> bool:
        return bool(self.issues)


class AgentResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    agent: str
    criteria: tuple[CriterionResult, ...]
    rubric_version: str
    prompt_version: str
    provider: str
    model: str
    input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)
    # The answer as received, so flagged criteria can be inspected and analyst
    # corrections stay separate from the original AI output.
    raw_text: str

    @property
    def flagged(self) -> bool:
        return any(c.flagged for c in self.criteria)

    @property
    def flagged_criteria(self) -> tuple[str, ...]:
        return tuple(c.criterion_id for c in self.criteria if c.flagged)
