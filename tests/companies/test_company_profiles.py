import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.agents import load_agent
from app.agents.transcript import Transcript
from app.agents.precheck.rules import AgentRules as SharedAgentRules, load_rules
from app.companies import (
    CALL_TYPES,
    AgentRules,
    CompanyConfigError,
    MissingRulesError,
    UnknownCompanyError,
    install_companies,
    load_all_companies,
    load_company,
)
from app.companies.profile import COMPANIES_DIR
from app.config import Settings
from app.evaluation import build_company_precheck, precheck_context, resolve_company_call
from app.llm import LLMClient
from app.llm.providers.fake import FakeProvider
from app.main import create_app
from tests.companies.results import complete_results

AGGREGATE_URL = "/evaluations/call-123/aggregate"


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
def transcript() -> Transcript:
    return Transcript.model_validate({
        "call_id": "TEST-1",
        "segments": [
            {
                "segment_id": "S1",
                "speaker": "representative",
                "start": 0.0,
                "end": 1.0,
                "text": "İyi günler, Kapadokya Konak, ben Selin.",
            },
            {"segment_id": "S2", "speaker": "customer", "start": 1.0, "end": 2.0, "text": "Oda bakar mısınız?"},
        ],
    })


def test_same_call_type_selects_different_agents_per_company():
    ege = load_company("ege-mavi").agents_for("booking")
    konak = load_company("kapadokya-konak").agents_for("booking")

    assert ege != konak
    assert "sales" in ege and "procedure" in ege
    assert "sales" not in konak and "procedure" not in konak

    ege_cancel = load_company("ege-mavi").agents_for("cancellation")
    konak_cancel = load_company("kapadokya-konak").agents_for("cancellation")
    assert "sales" not in ege_cancel
    assert ege_cancel != konak_cancel


def test_sow_call_types_are_known_and_reservation_is_not():
    profile = load_company("ege-mavi")
    for call_type in CALL_TYPES:
        assert profile.agents_for(call_type)

    resolve_company_call("ege-mavi", "booking")

    with pytest.raises(CompanyConfigError, match="unknown call type 'reservation'"):
        profile.agents_for("reservation")

    client = TestClient(create_app())
    one = [complete_results(profile, "booking")[0].model_dump()]
    response = client.post(
        AGGREGATE_URL,
        json={"company_id": "ege-mavi", "call_type": "reservation", "agent_results": one},
    )
    assert response.status_code == 422
    assert "unknown call type" in response.json()["detail"]


def test_company_rules_use_the_shared_agent_rules_shape():
    ege = load_company("ege-mavi")
    shared = load_rules()
    assert AgentRules is SharedAgentRules
    assert ege.rules.agents_by_call_type == shared.agents_by_call_type
    for company_id in ("ege-mavi", "kapadokya-konak"):
        data = json.loads((COMPANIES_DIR / company_id / "agent_rules.json").read_text(encoding="utf-8"))
        assert data["call_types"] == list(CALL_TYPES)
        assert "agents_by_call_type" in data
        assert "product_knowledge" in data["agents_by_call_type"]["booking"]
        assert "problem_resolution" in data["agents_by_call_type"]["booking"]
        assert "product" not in data["agents_by_call_type"]["booking"]
        assert "resolution" not in data["agents_by_call_type"]["booking"]


def test_product_knowledge_keeps_requires_company_data():
    for company_id in ("ege-mavi", "kapadokya-konak"):
        raw = json.loads(
            (COMPANIES_DIR / company_id / "rubric" / "rubric.json").read_text(encoding="utf-8")
        )
        assert raw["agents"]["product_knowledge"]["requires_company_data"] is True
        profile = load_company(company_id)
        assert profile.rubric.agents["product_knowledge"].requires_company_data is True
        assert profile.rubric.agents["communication"].requires_company_data is False


def test_profiles_live_under_the_company_directory():
    assert (COMPANIES_DIR / "ege-mavi" / "agent_rules.json").is_file()
    assert (COMPANIES_DIR / "kapadokya-konak" / "rubric" / "rubric.json").is_file()


def test_unknown_company_id_has_no_fallback():
    with pytest.raises(UnknownCompanyError, match="unknown company_id 'no-such-hotel'"):
        load_company("no-such-hotel")
    with pytest.raises(UnknownCompanyError):
        load_company("../ege-mavi")


def test_missing_rules_file(tmp_path: Path):
    (tmp_path / "orphan-hotel").mkdir()

    with pytest.raises(MissingRulesError, match="missing rules file for company 'orphan-hotel'"):
        load_company("orphan-hotel", root=tmp_path)


def test_load_all_companies_loads_shipped_profiles():
    profiles = load_all_companies()
    assert set(profiles) == {"ege-mavi", "kapadokya-konak", "e6ae0246-7471-47bd-8806-2947db9ec199"}
    assert profiles["ege-mavi"].agents_for("booking")[0] == "communication"


def test_load_all_companies_rejects_invalid_profile(tmp_path: Path):
    (tmp_path / "bad-hotel").mkdir()
    (tmp_path / "bad-hotel" / "agent_rules.json").write_text("{not json", encoding="utf-8")

    with pytest.raises(CompanyConfigError, match="invalid rules file for company 'bad-hotel'"):
        load_all_companies(tmp_path)


def test_precheck_context_uses_installed_profiles_not_disk(monkeypatch):
    from app.companies import profile as profile_mod

    profiles = load_all_companies()
    install_companies(profiles)

    def boom(*args, **kwargs):
        raise AssertionError("should not re-read company files from disk")

    monkeypatch.setattr(profile_mod, "load_company", boom)
    monkeypatch.setattr(profile_mod, "load_all_companies", boom)

    precheck = precheck_context("ege-mavi")
    specialists = resolve_company_call("ege-mavi", "booking")
    assert precheck is profiles["ege-mavi"]
    assert specialists is profiles["ege-mavi"]


def test_build_company_precheck_passes_profile_rules():
    profile = precheck_context("ege-mavi")
    settings = Settings(_env_file=None, llm_provider="fake", precheck_max_tool_rounds=1)
    llm = LLMClient(FakeProvider([]), timeout_s=5, max_retries=0)
    runner = build_company_precheck(llm, settings, "ege-mavi")
    assert runner._rules is profile.rules


def test_precheck_and_specialists_read_the_same_company_profile():
    precheck = precheck_context("kapadokya-konak")
    specialists = resolve_company_call("kapadokya-konak", "cancellation")

    assert precheck.company_id == specialists.company_id == "kapadokya-konak"
    assert precheck.rubric.rubric_version == "kapadokya-1"
    assert specialists.agents_for("cancellation") == ("communication", "problem_resolution")
    assert "sales" in precheck.rubric.agents
    assert "product_knowledge" in precheck.rubric.agents


@pytest.mark.anyio
async def test_agent_output_records_the_company_rubric_version(transcript: Transcript):
    profile = load_company("kapadokya-konak")
    payload = {
        "agent": "communication",
        "criteria": [
            {"criterion_id": "COM1", "score": 5, "reason": "Konak adı söylendi.", "evidence_segment_ids": ["S1"]},
            {"criterion_id": "COM2", "score": 4, "reason": "Oda sakin anlatıldı.", "evidence_segment_ids": ["S1"]},
        ],
    }
    agent = load_agent(
        "communication",
        LLMClient(FakeProvider([json.dumps(payload, ensure_ascii=False)]), timeout_s=5),
        rubric=profile.rubric,
    )

    result = await agent.evaluate(transcript)

    assert result.rubric_version == "kapadokya-1"
    assert [item.criterion_id for item in result.criteria] == ["COM1", "COM2"]


def test_ege_rubric_version_differs_from_kapadokya():
    assert load_company("ege-mavi").rubric.rubric_version == "ege-mavi-1"
    assert load_company("kapadokya-konak").rubric.rubric_version == "kapadokya-1"


def test_cancellation_scores_without_the_unselected_sales_agent():
    client = TestClient(create_app())
    profile = load_company("ege-mavi")
    assert "sales" in profile.rubric.agents
    assert "sales" not in profile.agents_for("cancellation")
    results = [item.model_dump() for item in complete_results(profile, "cancellation")]

    response = client.post(
        AGGREGATE_URL,
        json={"company_id": "ege-mavi", "call_type": "cancellation", "agent_results": results},
    )

    assert response.status_code == 200
    assert response.json()["rubric_version"] == "ege-mavi-1"
    assert [agent["agent"] for agent in response.json()["agents"]] == [
        "communication",
        "product_knowledge",
        "procedure",
        "problem_resolution",
    ]


def test_booking_aggregate_accepts_product_knowledge_results():
    client = TestClient(create_app())
    profile = load_company("ege-mavi")
    results = [item.model_dump() for item in complete_results(profile, "booking")]

    response = client.post(
        AGGREGATE_URL,
        json={"company_id": "ege-mavi", "call_type": "booking", "agent_results": results},
    )

    assert response.status_code == 200
    agents = [agent["agent"] for agent in response.json()["agents"]]
    assert "product_knowledge" in agents
    assert "problem_resolution" in agents
    assert "product" not in agents
    assert "resolution" not in agents


def test_unknown_company_on_aggregate_is_404_and_missing_id_is_422():
    client = TestClient(create_app())
    profile = load_company("ege-mavi")
    one = [complete_results(profile, "cancellation")[0].model_dump()]

    unknown = client.post(
        AGGREGATE_URL,
        json={"company_id": "no-such-hotel", "call_type": "cancellation", "agent_results": one},
    )
    missing = client.post(AGGREGATE_URL, json={"call_type": "cancellation", "agent_results": one})

    assert unknown.status_code == 404
    assert "unknown company_id" in unknown.json()["detail"]
    assert "ege-mavi" not in unknown.json()["detail"]
    assert missing.status_code == 422
    assert "overall_score" not in missing.json()
