import copy
import json
from pathlib import Path

import pytest

from app.agents.errors import AgentOutputError
from app.agents.result import CriterionResult
from app.agents.validation import output_schema, validate_output

FIXTURES = Path(__file__).parent / "fixtures"
SEGMENTS = frozenset({"S1", "S2", "S3", "S4"})
IDS = ("COM1", "COM2", "COM3")


def fixture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def valid_data() -> dict:
    return json.loads(fixture("valid.json"))


def run(data) -> tuple:
    text = data if isinstance(data, str) else json.dumps(data, ensure_ascii=False)
    return validate_output(text, "communication", IDS, SEGMENTS)


def with_criterion(index: int, **changes) -> dict:
    data = valid_data()
    data["criteria"][index].update(changes)
    return data


# --- valid output ---------------------------------------------------------------------


def test_valid_fixture_passes_unflagged():
    out = run(fixture("valid.json"))
    assert [c.criterion_id for c in out] == list(IDS)
    assert [c.score for c in out] == [5, 4, None]
    assert out[1].evidence_segment_ids == ("S2", "S3")
    assert not any(c.flagged for c in out)


def test_results_follow_rubric_order():
    data = valid_data()
    data["criteria"].reverse()
    assert [c.criterion_id for c in run(data)] == list(IDS)


def test_null_score_with_empty_reason_and_no_evidence_is_accepted():
    out = run(with_criterion(2, score=None, reason="", evidence_segment_ids=[]))
    assert out[2].score is None and not out[2].flagged


def test_extra_keys_are_ignored():
    data = with_criterion(0, confidence=0.9)
    data["notes"] = "x"
    assert not any(c.flagged for c in run(data))


# --- rejected: structure ----------------------------------------------------------------


def test_malformed_fixture_is_rejected():
    with pytest.raises(AgentOutputError, match="malformed JSON"):
        run(fixture("malformed.txt"))


def test_fenced_json_is_rejected():
    with pytest.raises(AgentOutputError, match="malformed JSON"):
        run("```json\n" + fixture("valid.json") + "\n```")


def _structural_cases():
    wrong_agent = valid_data()
    wrong_agent["agent"] = "sales"
    not_list = valid_data()
    not_list["criteria"] = {"COM1": {}}
    not_object = valid_data()
    not_object["criteria"][1] = "COM2"
    no_id = valid_data()
    no_id["criteria"][1]["criterion_id"] = 2
    duplicate = valid_data()
    duplicate["criteria"].append(copy.deepcopy(duplicate["criteria"][0]))
    missing = valid_data()
    missing["criteria"].pop()
    unexpected = valid_data()
    unexpected["criteria"].append(
        {"criterion_id": "COM9", "score": 1, "reason": "r", "evidence_segment_ids": ["S1"]}
    )
    return [
        ([], "top level must be an object"),
        (wrong_agent, "agent does not match 'communication'"),
        (not_list, "criteria must be a list"),
        (not_object, r"criteria\[1\] must be an object with a string criterion_id"),
        (no_id, r"criteria\[1\] must be an object with a string criterion_id"),
        (duplicate, "duplicate criteria: COM1"),
        (missing, "missing criteria: COM3"),
        (unexpected, "unexpected criteria: 1"),  # a count: an unknown id may be call text
    ]


@pytest.mark.parametrize("payload, message", _structural_cases())
def test_structural_problems_are_rejected(payload, message):
    with pytest.raises(AgentOutputError, match=message):
        run(payload)


@pytest.mark.parametrize("copies", [1, 2], ids=["unexpected", "duplicate-unexpected"])
def test_rejection_message_never_contains_an_unknown_criterion_id(copies):
    # The model may echo transcript or company data as an id; the message is logged (AC15).
    data = valid_data()
    for _ in range(copies):
        data["criteria"].append({"criterion_id": "Ahmet Kaya 0532", "score": 1, "reason": "r",
                                 "evidence_segment_ids": ["S1"]})
    with pytest.raises(AgentOutputError) as exc:
        run(data)
    assert "Ahmet" not in str(exc.value)


def test_rejection_message_never_contains_reason_text():
    data = with_criterion(0, reason="GİZLİ METİN")
    data["agent"] = "sales"
    with pytest.raises(AgentOutputError) as exc:
        run(data)
    assert "GİZLİ" not in str(exc.value)


# --- flagged: one criterion -------------------------------------------------------------


def test_score_out_of_range_fixture_is_flagged():
    out = run(fixture("score_out_of_range.json"))
    assert out[1].score is None and out[1].flagged
    assert out[1].issues == ("score must be an integer 0-5 or null, got 7",)
    assert out[1].reason.startswith("Nazik")
    assert not out[0].flagged and not out[2].flagged


def test_missing_reason_fixture_is_flagged():
    out = run(fixture("missing_reason.json"))
    assert out[0].score is None and out[0].reason == ""
    assert out[0].issues == ("reason is missing",)


def test_unknown_segment_fixture_is_flagged():
    out = run(fixture("unknown_segment.json"))
    assert out[0].score is None
    assert out[0].evidence_segment_ids == ("S1",)
    assert out[0].issues == ("unknown segment id 'S99'",)


@pytest.mark.parametrize("score", ["4", 4.0, True, -1, 6])
def test_invalid_score_types_are_flagged(score):
    out = run(with_criterion(0, score=score))
    assert out[0].score is None
    assert out[0].issues == (f"score must be an integer 0-5 or null, got {score!r}",)


@pytest.mark.parametrize("sid", ["s1", " S1", "S1 "])
def test_evidence_ids_are_matched_exactly(sid):
    out = run(with_criterion(0, evidence_segment_ids=[sid]))
    assert out[0].score is None
    assert f"unknown segment id {sid!r}" in out[0].issues


def test_assessed_criterion_without_evidence_is_flagged():
    out = run(with_criterion(0, evidence_segment_ids=[]))
    assert out[0].score is None
    assert out[0].issues == ("assessed criterion has no evidence",)


def test_empty_reason_on_assessed_criterion_is_flagged():
    out = run(with_criterion(0, reason="  "))
    assert out[0].score is None
    assert out[0].issues == ("reason is empty on an assessed criterion",)


def test_evidence_not_a_list_is_flagged():
    out = run(with_criterion(0, evidence_segment_ids="S1"))
    assert out[0].score is None and out[0].evidence_segment_ids == ()
    assert "evidence_segment_ids must be a list of strings" in out[0].issues


def test_null_score_with_unknown_evidence_is_flagged():
    out = run(with_criterion(2, evidence_segment_ids=["S99"]))
    assert out[2].flagged and out[2].issues == ("unknown segment id 'S99'",)


def test_missing_score_key_is_flagged_not_read_as_null():
    data = valid_data()
    del data["criteria"][0]["score"]
    out = run(data)
    assert out[0].score is None
    assert out[0].issues == ("score is missing",)


def test_all_problems_of_a_criterion_are_listed():
    out = run(with_criterion(0, score=9, reason="", evidence_segment_ids=["S99"]))
    assert out[0].issues == (
        "score must be an integer 0-5 or null, got 9",
        "reason is empty on an assessed criterion",
        "unknown segment id 'S99'",
    )


# --- provider schema --------------------------------------------------------------------


def test_output_schema_shape():
    schema = output_schema("communication", IDS)
    assert schema["required"] == ["agent", "criteria"]
    assert schema["properties"]["agent"] == {"type": "string", "enum": ["communication"]}
    item = schema["properties"]["criteria"]["items"]
    assert item["properties"]["criterion_id"] == {"type": "string", "enum": ["COM1", "COM2", "COM3"]}
    assert item["properties"]["score"] == {"anyOf": [{"type": "integer"}, {"type": "null"}]}
    assert item["required"] == ["criterion_id", "score", "reason", "evidence_segment_ids", "customer_error_only"]


# --- customer errors (SCRUM-98) -----------------------------------------------------------


@pytest.mark.parametrize("score", [0, 2, 4])
def test_a_score_lowered_only_by_the_customer_is_not_counted(score):
    out = run(with_criterion(1, score=score, customer_error_only=True))
    assert out[1].score is None
    assert out[1].customer_error_only
    assert out[1].reason and out[1].evidence_segment_ids == ("S2", "S3")  # the explanation stays
    assert not out[1].flagged


def test_a_full_score_is_kept_because_nothing_lowered_it():
    out = run(with_criterion(1, score=5, customer_error_only=True))
    assert (out[1].score, out[1].customer_error_only) == (5, False)


def test_a_score_lowered_by_the_representative_is_kept():
    out = run(with_criterion(1, score=1, customer_error_only=False))
    assert (out[1].score, out[1].customer_error_only) == (1, False)


def test_customer_error_only_must_be_true_or_false():
    out = run(with_criterion(1, score=1, customer_error_only="yes"))
    assert out[1].flagged and out[1].score is None and not out[1].customer_error_only


def test_a_result_cannot_carry_a_score_that_only_the_customer_lowered():
    """The same rule for results that reach the aggregate endpoint from outside."""
    with pytest.raises(ValueError, match="customer"):
        CriterionResult(
            criterion_id="COM1", score=2, reason="x", evidence_segment_ids=("S1",), customer_error_only=True
        )
