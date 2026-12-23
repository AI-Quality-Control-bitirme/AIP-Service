import pytest
from pydantic import ValidationError

from app.agents.rubric import Rubric
from tests.support import load_rubric

CRITERION = {"criterion_id": "COM1", "name": "Greeting", "definition": "d", "example_fail": "e"}


def make_rubric(criteria) -> Rubric:
    return Rubric.model_validate({
        "rubric_version": "test",
        "scale": "0-5",
        "agents": {"communication": {"title": "C", "criteria": criteria}},
        "scoring": {
            "weights": {criterion["criterion_id"]: 1.0 for criterion in criteria},
            "mandatory_criteria": [],
        },
    })


def test_default_rubric_has_communication_criteria():
    rubric = load_rubric()
    assert rubric.rubric_version == "draft-0.3"
    assert rubric.agents["communication"].criterion_ids == ("COM1", "COM2", "COM3")
    assert rubric.agents["communication"].criteria[0].name == "Greeting"


def test_rubric_keeps_turkish_characters():
    criterion = load_rubric().agents["communication"].criteria[1]
    assert "bakmıyorum" in criterion.example_fail


def test_duplicate_criterion_ids_are_rejected():
    with pytest.raises(ValidationError, match="duplicate criterion_id: COM1"):
        make_rubric([CRITERION, CRITERION])


def test_malformed_criterion_id_is_rejected():
    with pytest.raises(ValidationError):
        make_rubric([{**CRITERION, "criterion_id": "COM 1"}])
