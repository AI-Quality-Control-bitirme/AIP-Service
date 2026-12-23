"""Validation of an agent's LLM answer (AC07).

Two levels:
- The structure is wrong (not JSON, wrong agent, criteria missing, extra or repeated):
  the whole answer is rejected with AgentOutputError and no result exists.
- One criterion is wrong (score, reason or evidence): only that criterion is flagged.
  It loses its score, keeps the evidence IDs that exist, and lists every problem.

A score that only the customer's own mistake lowered is not counted (SCRUM-98): it becomes null,
so it cannot reduce the representative's result, whatever number the LLM gave.

Messages name criteria and problems only; they never repeat reasons or transcript text.
"""

import json
from collections import Counter
from collections.abc import Sequence, Set
from typing import Any

from app.agents.errors import AgentOutputError
from app.agents.result import CriterionResult


def output_schema(agent: str, criterion_ids: Sequence[str]) -> dict[str, Any]:
    """Shape only, for the provider's structured output. The rules are checked below."""
    return {
        "type": "object",
        "properties": {
            "agent": {"type": "string", "enum": [agent]},
            "criteria": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "criterion_id": {"type": "string", "enum": list(criterion_ids)},
                        "score": {"anyOf": [{"type": "integer"}, {"type": "null"}]},
                        "reason": {"type": "string"},
                        "evidence_segment_ids": {"type": "array", "items": {"type": "string"}},
                        "customer_error_only": {"type": "boolean"},
                    },
                    "required": ["criterion_id", "score", "reason", "evidence_segment_ids", "customer_error_only"],
                },
            },
        },
        "required": ["agent", "criteria"],
    }


def validate_output(
    text: str, agent: str, criterion_ids: Sequence[str], segment_ids: Set[str]
) -> tuple[CriterionResult, ...]:
    """Return one result per criterion in rubric order, or raise AgentOutputError."""
    items = _check_structure(text, agent, criterion_ids)
    return tuple(_check_criterion(items[cid], segment_ids) for cid in criterion_ids)


def _check_structure(text: str, agent: str, criterion_ids: Sequence[str]) -> dict[str, dict]:
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        # str(exc) is the parser message and position only, not the document.
        raise AgentOutputError(f"malformed JSON: {exc}") from None
    if not isinstance(data, dict):
        raise AgentOutputError("top level must be an object")
    if data.get("agent") != agent:
        raise AgentOutputError(f"agent does not match {agent!r}")
    criteria = data.get("criteria")
    if not isinstance(criteria, list):
        raise AgentOutputError("criteria must be a list")
    for i, item in enumerate(criteria):
        if not isinstance(item, dict) or not isinstance(item.get("criterion_id"), str):
            raise AgentOutputError(f"criteria[{i}] must be an object with a string criterion_id")

    counts = Counter(item["criterion_id"] for item in criteria)
    expected = set(criterion_ids)
    # Only rubric ids are named in the message, because it is logged: an id the rubric does
    # not know is model output and may echo transcript text or company data (AC15).
    duplicate = sorted(cid for cid, n in counts.items() if n > 1 and cid in expected)
    missing = sorted(expected - counts.keys())
    for label, ids in (("duplicate", duplicate), ("missing", missing)):
        if ids:
            raise AgentOutputError(f"{label} criteria: {', '.join(ids)}")
    unexpected = counts.keys() - expected
    if unexpected:
        raise AgentOutputError(f"unexpected criteria: {len(unexpected)}")
    return {item["criterion_id"]: item for item in criteria}


def _check_criterion(item: dict, segment_ids: Set[str]) -> CriterionResult:
    issues: list[str] = []

    if "score" not in item:
        # A dropped key must not pass as "not assessable".
        issues.append("score is missing")
    score = item.get("score")
    # bool is a subclass of int, and 4.0 is not an integer score: both are invalid.
    if score is not None and not (type(score) is int and 0 <= score <= 5):
        issues.append(f"score must be an integer 0-5 or null, got {score!r}")
    assessed = score is not None

    reason = item.get("reason")
    if not isinstance(reason, str):
        issues.append("reason is missing")
        reason = ""
    elif assessed and not reason.strip():
        issues.append("reason is empty on an assessed criterion")

    evidence = item.get("evidence_segment_ids")
    given: list[str] = []
    if isinstance(evidence, list) and all(isinstance(sid, str) for sid in evidence):
        given = evidence
    else:
        issues.append("evidence_segment_ids must be a list of strings")
        if isinstance(evidence, list):
            given = [sid for sid in evidence if isinstance(sid, str)]
    if assessed and not given:
        issues.append("assessed criterion has no evidence")
    for sid in given:
        if sid not in segment_ids:
            issues.append(f"unknown segment id {sid!r}")
    known = tuple(sid for sid in given if sid in segment_ids)

    customer_error_only = item.get("customer_error_only", False)
    if not isinstance(customer_error_only, bool):
        issues.append("customer_error_only must be true or false")
        customer_error_only = False
    if score == 5:  # nothing lowered it
        customer_error_only = False

    return CriterionResult(
        criterion_id=item["criterion_id"],
        score=None if issues or customer_error_only else score,
        reason=reason,
        evidence_segment_ids=known,
        issues=tuple(issues),
        customer_error_only=customer_error_only,
    )
