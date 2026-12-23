import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

import app.main as main_module
from app.aggregation import AggregateValidationError, aggregate_agent_results
from app.agents.result import AgentResult
from app.agents.rubric import Rubric, load_rubric
from app.api.evaluations import get_evaluation_profile
from app.companies import CompanyConfigError, load_company
from app.main import create_app
from tests.companies.results import complete_results

FIXTURES = Path(__file__).parent / "fixtures" / "aggregation"
AGGREGATE_URL = "/evaluations/call-123/aggregate"


def fixture_json(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def fixture_rubric() -> Rubric:
    return load_rubric(FIXTURES / "rubric.json")


def as_request(results, company_id="fixture-hotel", call_type="booking"):
    return {"company_id": company_id, "call_type": call_type, "agent_results": results}


def fixture_client(rubric: Rubric) -> TestClient:
    app = create_app()

    def override():
        return rubric, tuple(rubric.agents)

    app.dependency_overrides[get_evaluation_profile] = override
    return TestClient(app)


def full_agent_results() -> list[dict]:
    return [fixture_json("communication_full.json"), fixture_json("product_knowledge.json")]


def production_agent_results() -> list[dict]:
    """The fixture results, labelled with the production rubric version."""
    results = full_agent_results()
    for result in results:
        result["rubric_version"] = "draft-0.3"
    return results


def test_full_coverage_combines_communication_and_product_knowledge_fixtures():
    client = fixture_client(fixture_rubric())

    response = client.post(AGGREGATE_URL, json=as_request(full_agent_results()))

    assert response.status_code == 200
    body = response.json()
    assert body["overall_score"] == 75.0
    assert body["coverage"] == 100.0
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


def test_default_endpoint_uses_the_company_rubric_for_the_selected_agents():
    client = TestClient(create_app())
    profile = load_company("ege-mavi")
    results = complete_results(profile, "cancellation")

    response = client.post(
        AGGREGATE_URL,
        json=as_request(
            [item.model_dump() for item in results],
            company_id="ege-mavi",
            call_type="cancellation",
        ),
    )

    assert response.status_code == 200
    assert response.json()["rubric_version"] == "ege-mavi-1"
    assert response.json()["coverage"] == 100.0
    assert "sales" not in {agent["agent"] for agent in response.json()["agents"]}


def test_injected_production_rubric_scores_draft_0_3():
    client = fixture_client(load_rubric())

    response = client.post(AGGREGATE_URL, json=as_request(production_agent_results()))

    assert response.status_code == 200
    assert response.json()["overall_score"] == 72.0
    assert response.json()["rubric_version"] == "draft-0.3"
    assert response.json()["coverage"] == 100.0
    assert response.json()["review_required"] is False


def test_application_loads_rubric_once_when_created(monkeypatch):
    actual_loader = main_module.load_rubric
    load_count = 0

    def counted_loader():
        nonlocal load_count
        load_count += 1
        return actual_loader()

    monkeypatch.setattr(main_module, "load_rubric", counted_loader)
    app = main_module.create_app()
    profile = load_company("ege-mavi")
    results = [item.model_dump() for item in complete_results(profile, "cancellation")]

    with TestClient(app) as client:
        for _ in range(2):
            response = client.post(
                AGGREGATE_URL,
                json=as_request(results, company_id="ege-mavi", call_type="cancellation"),
            )
            assert response.status_code == 200

    assert load_count == 1


def test_application_loads_companies_once_when_created(monkeypatch):
    actual_loader = main_module.load_all_companies
    load_count = 0

    def counted_loader():
        nonlocal load_count
        load_count += 1
        return actual_loader()

    monkeypatch.setattr(main_module, "load_all_companies", counted_loader)
    app = main_module.create_app()
    profile = load_company("ege-mavi")
    results = [item.model_dump() for item in complete_results(profile, "cancellation")]

    with TestClient(app) as client:
        for _ in range(2):
            response = client.post(
                AGGREGATE_URL,
                json=as_request(results, company_id="ege-mavi", call_type="cancellation"),
            )
            assert response.status_code == 200

    assert load_count == 1
    assert set(app.state.companies) == {"ege-mavi", "kapadokya-konak", "e6ae0246-7471-47bd-8806-2947db9ec199"}


def test_application_creation_fails_when_company_config_is_invalid(monkeypatch):
    def fail_to_load_companies():
        raise CompanyConfigError("invalid company configuration")

    monkeypatch.setattr(main_module, "load_all_companies", fail_to_load_companies)

    with pytest.raises(CompanyConfigError, match="invalid company configuration"):
        main_module.create_app()


def test_application_creation_fails_when_rubric_is_invalid(monkeypatch):
    def fail_to_load_rubric():
        raise ValueError("invalid rubric configuration")

    monkeypatch.setattr(main_module, "load_rubric", fail_to_load_rubric)

    with pytest.raises(ValueError, match="invalid rubric configuration"):
        main_module.create_app()


def test_null_mandatory_criterion_is_a_named_coverage_gap_and_requires_review():
    client = fixture_client(fixture_rubric())
    results = [
        fixture_json("communication_partial_null.json"),
        fixture_json("product_knowledge.json"),
    ]

    response = client.post(AGGREGATE_URL, json=as_request(results))

    assert response.status_code == 200
    body = response.json()
    assert body["overall_score"] == 77.14
    assert body["coverage"] == 87.5
    assert body["review_required"] is True
    assert body["coverage_gaps"] == [
        {"agent": "communication", "criterion_id": "COM3", "name": "Closing"}
    ]
    assert body["missing_mandatory_criteria"] == body["coverage_gaps"]


def test_null_optional_criterion_is_excluded_without_requiring_review():
    client = fixture_client(fixture_rubric())
    results = full_agent_results()
    results[1]["criteria"][0]["score"] = None

    response = client.post(AGGREGATE_URL, json=as_request(results))

    assert response.status_code == 200
    body = response.json()
    assert body["overall_score"] == 72.0
    assert body["coverage"] == 62.5
    assert body["review_required"] is False
    assert body["coverage_gaps"] == [
        {"agent": "product_knowledge", "criterion_id": "PK1", "name": "Product accuracy"}
    ]


def test_no_assessed_criteria_returns_zero_coverage_and_no_score():
    client = fixture_client(fixture_rubric())
    results = full_agent_results()
    for agent in results:
        for criterion in agent["criteria"]:
            criterion["score"] = None

    response = client.post(AGGREGATE_URL, json=as_request(results))

    assert response.status_code == 200
    assert response.json()["overall_score"] is None
    assert response.json()["coverage"] == 0.0
    assert response.json()["review_required"] is True


def test_validation_flags_require_review_even_when_criterion_is_optional():
    client = fixture_client(fixture_rubric())
    results = full_agent_results()
    results[1]["criteria"][0]["score"] = None
    results[1]["criteria"][0]["issues"] = ["unknown evidence segment"]

    response = client.post(AGGREGATE_URL, json=as_request(results))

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

    response = client.post(AGGREGATE_URL, json=as_request(results))

    assert response.status_code == 422
    assert "overall_score" not in response.json()


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("reason", "   "),
        ("evidence_segment_ids", []),
        ("evidence_segment_ids", ["  "]),
    ],
)
def test_assessed_criterion_requires_reason_and_evidence(field, value):
    client = fixture_client(fixture_rubric())
    results = full_agent_results()
    results[0]["criteria"][0][field] = value

    response = client.post(AGGREGATE_URL, json=as_request(results))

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
        json=as_request([communication, fixture_json("product_knowledge.json")]),
    )

    assert response.status_code == 422
    assert "missing=['COM3']" in response.json()["detail"]


def test_missing_agent_or_criteria_is_rejected_as_incomplete():
    client = fixture_client(fixture_rubric())

    response = client.post(AGGREGATE_URL, json=as_request([fixture_json("communication_full.json")]))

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
