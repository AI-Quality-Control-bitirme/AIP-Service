"""Validation of the precheck LLM answer (AC07).

Two levels, as in app/agents/validation.py:
- The structure is wrong (not JSON, not an object, a required top-level field missing or of
  the wrong type):
  the whole answer is rejected with PrecheckOutputError.
- A value is wrong (call type, product ID, evidence ID, dates): the value is cleared or
  dropped and a flag is added. Unknown extra keys are ignored.

Flags and messages name fields and IDs; they never repeat reasons or transcript text.
A removed product's mention comes from the LLM output, not from the transcript.
"""

import json
import re
from collections.abc import Set
from datetime import date, timedelta
from typing import Any

from app.agents.errors import PrecheckOutputError
from app.agents.precheck.rules import CALL_TYPES
from app.agents.precheck.schema import CustomerError, PrecheckExtraction, ProductMatch, Stay, TranscriptCorrection

_ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def validate_extraction(
    text: str, *, segment_ids: Set[str], product_ids: Set[str], segment_texts: dict[str, str] | None = None
) -> PrecheckExtraction:
    """Return the checked extraction, or raise PrecheckOutputError."""
    data = _check_structure(text)
    flags: list[str] = []

    ivr = _known_ids(data.get("ivr_segment_ids", []), "ivr_segment_ids", segment_ids, flags)
    segment_ids = set(segment_ids).difference(ivr)
    call_type = data.get("call_type")
    if call_type is None:
        flags.append("call_type: not identified")
    elif call_type not in CALL_TYPES:  # a string here; other types are rejected in _check_structure
        flags.append("call_type: unknown value")
        call_type = None
    call_evidence = _known_ids(
        data.get("call_type_evidence_segment_ids"),
        "call_type_evidence_segment_ids",
        segment_ids,
        flags,
    )
    if call_type is not None and not call_evidence:
        flags.append("call_type: no valid evidence")

    products = []
    for i, item in enumerate(data["products"]):
        product = _check_product(i, item, segment_ids, product_ids, flags)
        if product is not None:
            products.append(product)

    return PrecheckExtraction(
        ivr_segment_ids=tuple(dict.fromkeys(ivr)),
        call_type=call_type,
        call_type_evidence_segment_ids=call_evidence,
        products=tuple(products),
        stay=_check_stay(data["stay"], flags),
        customer_errors=_check_customer_errors(data.get("customer_errors", []), segment_ids, flags),
        transcript_corrections=_check_transcript_corrections(
            data.get("transcript_corrections", []), segment_ids, flags, segment_texts
        ),
        flags=tuple(flags),
    )


def _check_structure(text: str) -> dict[str, Any]:
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        # str(exc) is the parser message and position only, not the document.
        raise PrecheckOutputError(f"malformed JSON: {exc}") from None
    if not isinstance(data, dict):
        raise PrecheckOutputError("top level must be an object")
    for key in ("call_type", "call_type_evidence_segment_ids", "products", "stay"):
        if key not in data:
            raise PrecheckOutputError(f"{key} is missing")
    if data["call_type"] is not None and not isinstance(data["call_type"], str):
        raise PrecheckOutputError("call_type must be a string or null")
    if not isinstance(data["call_type_evidence_segment_ids"], list):
        raise PrecheckOutputError("call_type_evidence_segment_ids must be a list")
    products = data["products"]
    if not isinstance(products, list):
        raise PrecheckOutputError("products must be a list")
    for i, item in enumerate(products):
        if not isinstance(item, dict):
            raise PrecheckOutputError(f"products[{i}] must be an object")
    if not isinstance(data["stay"], dict):
        raise PrecheckOutputError("stay must be an object")
    for key in ("arrival_date", "departure_date"):
        if key not in data["stay"]:
            raise PrecheckOutputError(f"stay.{key} is missing")
    return data


def _known_ids(value: Any, field: str, segment_ids: Set[str], flags: list[str]) -> tuple[str, ...]:
    """Keep the evidence IDs that exist in the transcript; flag every other entry."""
    if not isinstance(value, list):
        flags.append(f"{field}: must be a list")
        return ()
    known = []
    for sid in value:
        if isinstance(sid, str) and sid in segment_ids:
            known.append(sid)
        else:
            # Never echo the value: the LLM may have put transcript text here (AC15).
            flags.append(f"{field}: unknown id")
    return tuple(known)


def _check_product(
    index: int, item: dict, segment_ids: Set[str], product_ids: Set[str], flags: list[str]
) -> ProductMatch | None:
    label = f"products[{index}]"
    mention = item.get("mention")
    if not isinstance(mention, str):
        flags.append(f"{label}.mention: must be a string")
        mention = ""

    product_id = item.get("product_id")
    if product_id is None:
        flags.append(f"{label}.product_id: not matched")
    elif not (isinstance(product_id, str) and product_id in product_ids):
        # Never echo the value (it may be transcript text, AC15); a non-string is never hashed.
        flags.append(f"{label}.product_id: unknown id")
        product_id = None

    evidence = _known_ids(
        item.get("evidence_segment_ids"), f"{label}.evidence_segment_ids", segment_ids, flags
    )
    if not evidence:
        flags.append(f"{label}: no valid evidence, removed (mention: {mention})")
        return None
    return ProductMatch(mention=mention, product_id=product_id, evidence_segment_ids=evidence)


def _check_customer_errors(value: Any, segment_ids: Set[str], flags: list[str]) -> tuple[CustomerError, ...]:
    """They only explain the call, so a bad one is dropped and never rejects the answer."""
    if not isinstance(value, list):
        flags.append("customer_errors: must be a list")
        return ()
    errors = []
    for i, item in enumerate(value):
        label = f"customer_errors[{i}]"
        if not isinstance(item, dict):
            flags.append(f"{label}: must be an object, removed")
            continue
        description = item.get("description")
        evidence = _known_ids(item.get("evidence_segment_ids"), f"{label}.evidence_segment_ids", segment_ids, flags)
        if not isinstance(description, str) or not description.strip():
            flags.append(f"{label}: no description, removed")
        elif not evidence:
            flags.append(f"{label}: no valid evidence, removed")
        else:
            errors.append(CustomerError(description=description.strip(), evidence_segment_ids=evidence))
    return tuple(errors)


def _check_transcript_corrections(
    value: Any, segment_ids: Set[str], flags: list[str], segment_texts: dict[str, str] | None
) -> tuple[TranscriptCorrection, ...]:
    """Keep only spelling-sized edits of known segments. A bad item is dropped."""
    if not isinstance(value, list):
        flags.append("transcript_corrections: must be a list")
        return ()
    corrections = []
    seen: set[str] = set()
    for i, item in enumerate(value):
        label = f"transcript_corrections[{i}]"
        if not isinstance(item, dict):
            flags.append(f"{label}: must be an object, removed")
            continue
        segment_id = item.get("segment_id")
        text = item.get("text")
        if not isinstance(segment_id, str) or segment_id not in segment_ids:
            flags.append(f"{label}: unknown id")
            continue
        if segment_id in seen:
            flags.append(f"{label}: duplicate id, removed")
            continue
        if not isinstance(text, str) or not text.strip():
            flags.append(f"{label}: no text, removed")
            continue
        cleaned = text.strip()
        original = (segment_texts or {}).get(segment_id)
        if original is not None:
            if cleaned == original:
                continue
            if abs(len(cleaned) - len(original)) > max(24, len(original) // 2):
                flags.append(f"{label}: rewrite too large, removed")
                continue
        seen.add(segment_id)
        corrections.append(TranscriptCorrection(segment_id=segment_id, text=cleaned, original=original or ""))
    return tuple(corrections)


def _check_stay(stay: dict, flags: list[str]) -> Stay:
    arrival = _parse_date(stay.get("arrival_date"))
    departure = _parse_date(stay.get("departure_date"))
    if arrival is _INVALID or departure is _INVALID:
        flags.append("stay: date is not a valid YYYY-MM-DD, both cleared")
        return Stay(arrival_date=None, departure_date=None)
    if arrival is not None and departure is None:
        departure = arrival + timedelta(days=1)
        flags.append("stay: departure missing, next day used")
    elif departure is not None and arrival is None:
        arrival = departure - timedelta(days=1)
        flags.append("stay: arrival missing, previous day used")
    if arrival is not None and departure <= arrival:
        flags.append("stay: departure_date is not after arrival_date, both cleared")
        return Stay(arrival_date=None, departure_date=None)
    adults, ages = stay.get("adults"), stay.get("child_ages")
    if type(adults) is not int or not 1 <= adults <= 30 or not isinstance(ages, list) or (
        len(ages) > 29 or any(type(age) is not int or not 0 <= age <= 17 for age in ages)
    ):
        adults, ages = None, None
    return Stay(arrival_date=arrival, departure_date=departure, adults=adults, child_ages=ages)


_INVALID = object()


def _parse_date(value: Any) -> date | None | object:
    """None stays None; anything that is not a real YYYY-MM-DD date is _INVALID."""
    if value is None:
        return None
    if not isinstance(value, str) or not _ISO_DATE.match(value):
        return _INVALID
    try:
        return date.fromisoformat(value)
    except ValueError:
        return _INVALID
