"""Precheck result models and the output schema sent to the LLM.

The schema gives the shape only (flat, all fields required). Dates are plain strings
there; their format and the IDs are checked in validation.py.
"""

from collections.abc import Sequence
from datetime import date
from typing import Any

from pydantic import BaseModel, ConfigDict

from app.agents.precheck.rules import CALL_TYPES


class ProductMatch(BaseModel):
    model_config = ConfigDict(frozen=True)

    mention: str
    product_id: str | None
    evidence_segment_ids: tuple[str, ...]


class CustomerError(BaseModel):
    """A mistake of the customer. It explains the call and never counts against the representative."""

    model_config = ConfigDict(frozen=True)

    description: str
    evidence_segment_ids: tuple[str, ...]


class Stay(BaseModel):
    model_config = ConfigDict(frozen=True)

    arrival_date: date | None
    departure_date: date | None
    adults: int | None = None
    child_ages: list[int] | None = None


class TranscriptCorrection(BaseModel):
    """A likely STT spelling fix. `original` is filled after validation."""

    model_config = ConfigDict(frozen=True)

    segment_id: str
    text: str
    original: str = ""


class PrecheckExtraction(BaseModel):
    model_config = ConfigDict(frozen=True)

    ivr_segment_ids: tuple[str, ...] = ()
    call_type: str | None
    call_type_evidence_segment_ids: tuple[str, ...]
    products: tuple[ProductMatch, ...]
    stay: Stay
    customer_errors: tuple[CustomerError, ...] = ()
    transcript_corrections: tuple[TranscriptCorrection, ...] = ()
    flags: tuple[str, ...]


def _nullable(schema: dict[str, Any]) -> dict[str, Any]:
    return {"anyOf": [schema, {"type": "null"}]}


def precheck_output_schema(product_ids: Sequence[str]) -> dict[str, Any]:
    """Shape only, for the provider's structured output. The rules are checked in validation."""
    segment_ids = {"type": "array", "items": {"type": "string"}}
    # Without a catalog no ID is possible, and an empty enum is not a valid schema.
    product_id = _nullable({"type": "string", "enum": list(product_ids)}) if product_ids else {"type": "null"}
    return {
        "type": "object",
        "properties": {
            "call_type": _nullable({"type": "string", "enum": list(CALL_TYPES)}),
            "ivr_segment_ids": segment_ids,
            "call_type_evidence_segment_ids": segment_ids,
            "products": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "mention": {"type": "string"},
                        "product_id": product_id,
                        "evidence_segment_ids": segment_ids,
                    },
                    "required": ["mention", "product_id", "evidence_segment_ids"],
                },
            },
            "stay": {
                "type": "object",
                "properties": {
                    "arrival_date": _nullable({"type": "string"}),
                    "departure_date": _nullable({"type": "string"}),
                    "adults": _nullable({"type": "integer"}),
                    "child_ages": _nullable({"type": "array", "items": {"type": "integer"}}),
                },
                "required": ["arrival_date", "departure_date", "adults", "child_ages"],
            },
            "customer_errors": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {"description": {"type": "string"}, "evidence_segment_ids": segment_ids},
                    "required": ["description", "evidence_segment_ids"],
                },
            },
            "transcript_corrections": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {"segment_id": {"type": "string"}, "text": {"type": "string"}},
                    "required": ["segment_id", "text"],
                },
            },
        },
        "required": [
            "ivr_segment_ids", "call_type", "call_type_evidence_segment_ids", "products", "stay",
            "customer_errors", "transcript_corrections",
        ],
    }
