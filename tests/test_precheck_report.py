"""Scoring of the SCRUM-28 precheck report. No network. `scripts/` is a namespace package
(no __init__.py); pytest's pythonpath = ["."] makes `scripts.precheck_report` importable."""

import pytest

from app.agents.precheck import PrecheckResult
from app.agents.precheck.schema import ProductMatch
from app.agents.tool_loop import LoopUsage
from scripts.precheck_report import CallScore, Row, check_answer_key, render_report, score_call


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


def _usage(requests: int, input_tokens: int, output_tokens: int) -> LoopUsage:
    return LoopUsage(
        provider="fake", model="m", requests=requests, input_tokens=input_tokens,
        output_tokens=output_tokens, llm_latency_s=0.0, retries=0, wall_s=0.0,
    )


def test_rejected_call_usage_counts_in_totals():
    rows = [Row("T01", "booking", ("A",), None, "PrecheckOutputError", usage=_usage(2, 100, 10))]

    report = render_report(rows, {"run_date": "2026-12-10"})

    assert "| total tokens | 110 |" in report
    assert "| total requests | 2 |" in report


def test_answer_key_valid():
    key = {"T01": {"expected_call_type": "booking", "expected_products": ["A"]}}
    assert check_answer_key(key, ("T01",)) == []


@pytest.mark.parametrize(
    "entry",
    [
        None,
        {"expected_call_type": "booking"},
        {"expected_call_type": "booking", "expected_products": None},
        {"expected_call_type": "booking", "expected_products": ["A", 3]},
        {"expected_call_type": 5, "expected_products": ["A"]},
    ],
    ids=["missing", "no-products", "null-products", "non-string-product", "non-string-type"],
)
def test_answer_key_problems_found(entry):
    key = {"T01": {"expected_call_type": "booking", "expected_products": []}}
    if entry is not None:
        key["T02"] = entry
    problems = check_answer_key(key, ("T01", "T02"))
    assert len(problems) == 1 and problems[0].startswith("T02")
