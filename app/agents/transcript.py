"""Diarized transcript as the agents receive it (SCRUM-60).

Only the two SoW speaker roles are accepted. Fields the Audio Service may add later
(call date, representative ID, ...) are ignored until its contract is fixed.
"""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Speaker = Literal["representative", "customer"]


class Segment(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore")

    segment_id: str = Field(min_length=1)
    speaker: Speaker
    start: float = Field(ge=0)
    end: float
    text: str

    @model_validator(mode="after")
    def _end_not_before_start(self) -> "Segment":
        if self.end < self.start:
            raise ValueError(f"segment {self.segment_id}: end must not be before start")
        return self


class Transcript(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore")

    call_id: str = Field(min_length=1)
    segments: tuple[Segment, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def _unique_segment_ids(self) -> "Transcript":
        seen: set[str] = set()
        for segment in self.segments:
            if segment.segment_id in seen:
                raise ValueError(f"duplicate segment_id: {segment.segment_id}")
            seen.add(segment.segment_id)
        return self

    @property
    def segment_ids(self) -> frozenset[str]:
        return frozenset(s.segment_id for s in self.segments)
