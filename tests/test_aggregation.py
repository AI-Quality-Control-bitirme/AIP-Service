import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.aggregation import AggregateValidationError, aggregate_agent_results
from app.agents.result import AgentResult
from app.agents.rubric import Rubric, load_rubric
from app.api.evaluations import get_rubric
from app.main import create_app

FIXTURES = Path(__file__).parent / "fixtures" / "aggregation"
AGGREGATE_URL = "/evaluations/call-123/aggregate"


def fixture_json(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def fixture_rubric() -> Rubric:
    return load_rubric(FIXTURES / "rubric.json")


def fixture_client(rubric: Rubric) -> TestClient:
    app = create_app()
    app.dependency_overrides[get_rubric] = lambda: rubric
    return TestClient(app)


def full_agent_results() -> list[dict]:
    return [fixture_json("communication_full.json"), fixture_json("product_knowledge.json")]


def test_full_coverage_combines_communication_and_product_knowledge_fixtures():
    client = fixture_client(fixture_rubric())

    response = client.post(AGGREGATE_URL, json=full_agent_results())

    assert response.status_code == 200
    body = response.json()
    assert body["overall_score"] == 75.0
    assert body["rubric_version"] == "test-uc08-0.1"
    assert [agent["agent"] for agent in body["agents"]] == [
        "communication",
        "product_knowledge",
    ]
    assert [item["contribution"] for item in body["criterion_contributions"]] == [
        12.5,
        20.0,
        7.5,
        30.0,
        5.0,
    ]
    assert body["coverage_gaps"] == []
    assert body["review_required"] is False
    assert "raw_text" not in body["agents"][0]


def test_default_endpoint_uses_the_production_versioned_rubric():
    client = TestClient(create_app())
    result = fixture_json("communication_full.json")
    result["rubric_version"] = "draft-0.2"

    response = client.post(AGGREGATE_URL, json=[result])

    assert response.status_code == 200
    assert response.json()["overall_score"] == 80.0
    assert response.json()["rubric_version"] == "draft-0.2"


def test_null_mandatory_criterion_is_a_named_coverage_gap_and_requires_review():
    client = fixture_client(fixture_rubric())
    results = [
        fixture_json("communication_partial_null.json"),
        fixture_json("product_knowledge.json"),
    ]

    response = client.post(AGGREGATE_URL, json=results)

    assert response.status_code == 200
    body = response.json()
    assert body["overall_score"] == 77.14
    assert body["review_required"] is True
    assert body["coverage_gaps"] == [
        {"agent": "communication", "criterion_id": "COM3", "name": "Closing"}
    ]
    assert body["missing_mandatory_criteria"] == body["coverage_gaps"]


def test_null_optional_criterion_is_excluded_without_requiring_review():
    client = fixture_client(fixture_rubric())
    results = full_agent_results()
    results[1]["criteria"][0]["score"] = None

    response = client.post(AGGREGATE_URL, json=results)

    assert response.status_code == 200
    body = response.json()
    assert body["overall_score"] == 72.0
    assert body["review_required"] is False
    assert body["coverage_gaps"] == [
        {"agent": "product_knowledge", "criterion_id": "PK1", "name": "Product accuracy"}
    ]


def test_validation_flags_require_review_even_when_criterion_is_optional():
    client = fixture_client(fixture_rubric())
    results = full_agent_results()
    results[1]["criteria"][0]["score"] = None
    results[1]["criteria"][0]["issues"] = ["unknown evidence segment"]

    response = client.post(AGGREGATE_URL, json=results)

    assert response.status_code == 200
    body = response.json()
    assert body["review_required"] is True
    assert body["validation_flags"] == [
        {
            "agent": "product_knowledge",
            "criterion_id": "PK1",
            "issues": ["unknown evidence segment"],
        }
    ]


def test_invalid_agent_payload_returns_422_without_partial_score():
    client = fixture_client(fixture_rubric())
    results = [fixture_json("invalid_agent.json"), fixture_json("product_knowledge.json")]

    response = client.post(AGGREGATE_URL, json=results)

    assert response.status_code == 422
    assert "overall_score" not in response.json()


def test_malformed_request_json_returns_422():
    client = fixture_client(fixture_rubric())

    response = client.post(AGGREGATE_URL, content='[{"agent":')

    assert response.status_code == 422
    assert "overall_score" not in response.json()


def test_missing_criterion_is_rejected_as_incomplete():
    client = fixture_client(fixture_rubric())
    communication = fixture_json("communication_full.json")
    communication["criteria"].pop()

    response = client.post(
        AGGREGATE_URL,
        json=[communication, fixture_json("product_knowledge.json")],
    )

    assert response.status_code == 422
    assert "missing=['COM3']" in response.json()["detail"]


def test_missing_agent_or_criteria_is_rejected_as_incomplete():
    client = fixture_client(fixture_rubric())

    response = client.post(AGGREGATE_URL, json=[fixture_json("communication_full.json")])

    assert response.status_code == 422
    assert "missing agent results" in response.json()["detail"]


def test_weight_change_requires_and_returns_a_new_rubric_version():
    rubric_data = json.loads((FIXTURES / "rubric.json").read_text(encoding="utf-8"))
    rubric_data["rubric_version"] = "test-uc08-0.2"
    rubric_data["scoring"]["weights"]["COM1"] = 2.0
    rubric = Rubric.model_validate(rubric_data)
    results_data = full_agent_results()
    for result in results_data:
        result["rubric_version"] = "test-uc08-0.2"
    results = [AgentResult.model_validate(item) for item in results_data]

    updated = aggregate_agent_results("call-123", results, rubric)

    assert updated.rubric_version == "test-uc08-0.2"
    assert updated.overall_score == 77.78


def test_agent_results_with_a_stale_rubric_version_are_rejected():
    rubric = fixture_rubric()
    results = [
        AgentResult.model_validate(fixture_json("communication_full.json")),
        AgentResult.model_validate(fixture_json("product_knowledge.json")),
    ]
    stale = results[0].model_copy(update={"rubric_version": "draft-0.1"})

    with pytest.raises(AggregateValidationError, match="expected 'test-uc08-0.1'"):
        aggregate_agent_results("call-123", [stale, results[1]], rubric)


def test_rubric_rejects_missing_weights():
    data = json.loads((FIXTURES / "rubric.json").read_text(encoding="utf-8"))
    del data["scoring"]["weights"]["PK2"]

    with pytest.raises(ValidationError, match="scoring.weights must cover every rubric criterion exactly"):
        Rubric.model_validate(data)
