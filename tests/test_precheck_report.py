"""Scoring of the SCRUM-28 precheck report. No network. `scripts/` is a namespace package
(no __init__.py); pytest's pythonpath = ["."] makes `scripts.precheck_report` importable."""

import pytest

from app.agents.precheck import PrecheckResult
from app.agents.precheck.schema import ProductMatch
from scripts.precheck_report import CallScore, score_call


def _result(call_type: str | None, product_ids: list[str | None]) -> PrecheckResult:
    return PrecheckResult.model_construct(
        call_type=call_type,
        products=tuple(
            ProductMatch(mention="m", product_id=pid, evidence_segment_ids=()) for pid in product_ids
        ),
    )


@pytest.mark.parametrize(
    ("result", "expected", "score"),
    [
        (_result("booking", ["A", "B"]), ("booking", ["A", "B"]), CallScore(True, True, True)),
        (_result("booking", ["B", "A", "A"]), ("booking", ["A", "B"]), CallScore(True, True, True)),
        (_result("booking", ["A", None]), ("booking", ["A", "B"]), CallScore(True, False, False)),
        (_result("enquiry", ["A", "B"]), ("booking", ["A", "B"]), CallScore(False, True, False)),
        (None, ("booking", ["A", "B"]), CallScore(False, False, False)),
    ],
    ids=["exact", "order", "missing-product", "wrong-call-type", "none"],
)
def test_score_call(result, expected, score):
    assert score_call(result, *expected) == score
