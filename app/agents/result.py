"""What an agent returns: one item per criterion, plus versions, model and usage (UC07, UC08)."""

from pydantic import BaseModel, ConfigDict, Field, model_validator


class CriterionResult(BaseModel):
    """A flagged criterion never carries a score; `issues` says what was wrong with it."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    criterion_id: str
    score: int | None = Field(ge=0, le=5, strict=True)
    reason: str
    evidence_segment_ids: tuple[str, ...]
    issues: tuple[str, ...] = ()
    # The only thing that would lower the score is the customer's own mistake. `reason` explains it.
    customer_error_only: bool = Field(default=False, strict=True)

    @model_validator(mode="after")
    def _validate_criterion_consistency(self) -> "CriterionResult":
        if self.issues and self.score is not None:
            raise ValueError("a flagged criterion cannot carry a score")
        if self.customer_error_only and self.score is not None:
            raise ValueError("a criterion that only the customer lowered cannot carry a score")
        if self.score is not None:
            if not self.reason.strip():
                raise ValueError("an assessed criterion must include a non-empty reason")
            if not self.evidence_segment_ids or any(
                not segment_id.strip() for segment_id in self.evidence_segment_ids
            ):
                raise ValueError("an assessed criterion must include transcript evidence")
        return self

    @property
    def flagged(self) -> bool:
        return bool(self.issues)


class AgentResult(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    agent: str
    criteria: tuple[CriterionResult, ...]
    rubric_version: str
    prompt_version: str
    provider: str
    model: str
    input_tokens: int = Field(ge=0, strict=True)
    output_tokens: int = Field(ge=0, strict=True)
    # The answer as received, so flagged criteria can be inspected and analyst
    # corrections stay separate from the original AI output.
    raw_text: str
    system_prompt: str = ""
    user_prompt: str = ""

    @property
    def flagged(self) -> bool:
        return any(c.flagged for c in self.criteria)

    @property
    def flagged_criteria(self) -> tuple[str, ...]:
        return tuple(c.criterion_id for c in self.criteria if c.flagged)
