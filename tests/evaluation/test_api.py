from datetime import date

import pytest

from app.api.evaluations import get_profile_loader
from app.companies import CompanyConfigError, SettingsUnavailableError, UnknownCompanyError, build_profile
from tests.companies.results import complete_results
from tests.support import admin_client, company_settings, http_server, profile, sample_ota_api, tool_endpoints, with_agent

URL = "/evaluations/call-123/aggregate"


def client(load):
    async def loader(company_id):
        return load(company_id)

    return admin_client({get_profile_loader: lambda: loader})


def body(results, call_type="booking"):
    return {"company_id": "c1", "call_type": call_type, "agent_results": [r.model_dump() for r in results]}


def test_aggregate_uses_the_settings_of_the_company():
    asked = []

    def load(company_id):
        asked.append(company_id)
        return profile()

    response = client(load).post(URL, json=body(complete_results(profile(), "booking")))

    assert response.status_code == 200
    assert response.json()["overall_score"] == 100.0
    assert asked == ["c1"]


def test_aggregate_does_not_need_an_agent_left_out_of_the_call_type():
    booking_only = build_profile(with_agent("product_knowledge", call_types=["booking"]))
    results = complete_results(booking_only, "cancellation")

    response = client(lambda _: booking_only).post(URL, json=body(results, "cancellation"))

    assert response.status_code == 200
    assert [agent["agent"] for agent in response.json()["agents"]] == ["communication"]


@pytest.mark.parametrize(
    ("error", "status"),
    [(UnknownCompanyError("unknown"), 404), (CompanyConfigError("invalid"), 422), (SettingsUnavailableError("down"), 503)],
)
def test_settings_errors_have_their_own_status(error, status):
    def load(company_id):
        raise error

    assert client(load).post(URL, json=body(complete_results(profile(), "booking"))).status_code == status


def test_unknown_call_type_and_missing_company_are_422():
    api = client(lambda _: build_profile(company_settings()))
    results = body(complete_results(profile(), "booking"))
    assert api.post(URL, json={**results, "call_type": "reservation"}).status_code == 422
    assert api.post(URL, json={k: v for k, v in results.items() if k != "company_id"}).status_code == 422


def test_evaluate_reads_the_settings_once_and_returns_their_version(monkeypatch):
    from app.api import evaluations
    from app.config import Settings
    from app.llm import LLMClient
    from app.llm.providers.fake import FakeProvider
    from tests.evaluation.test_run import COM, PK, TRANSCRIPT, agent_answers, precheck_answer

    monkeypatch.setattr(
        evaluations, "build_llm_client",
        lambda _: LLMClient(FakeProvider([precheck_answer()], by_agent=agent_answers(COM, PK)), timeout_s=5),
    )
    asked = []

    with http_server(sample_ota_api) as (url, _):
        settings = Settings(
            _env_file=None, llm_provider="gemini", gemini_api_key="x", precheck_max_tool_rounds=0,
            tool_private_hosts=url.removeprefix("http://"),
        )
        monkeypatch.setattr(evaluations, "get_settings", lambda: settings)

        def load(company_id):
            asked.append(company_id)
            return build_profile(company_settings(tool_endpoints=tool_endpoints(url)))

        body = {"company_id": "c1", "transcript": TRANSCRIPT.model_dump(mode="json")}
        response = client(load).post("/evaluations/C1", json=body)

    assert response.status_code == 200
    assert response.json()["config_version"] == "draft-0.3"
    assert asked == ["c1"]


def test_progress_shows_the_rate_limit_wait_only_while_it_lasts(monkeypatch):
    from app.api import evaluations
    from app.config import Settings
    from app.llm import LLMClient, LLMRateLimitError
    from app.llm.providers.fake import FakeProvider
    from tests.evaluation.test_run import COM, PK, TRANSCRIPT, agent_answers, precheck_answer

    api = client(lambda _: build_profile(company_settings(tool_endpoints=tool_endpoints(url))))
    during = []

    async def sleep(_):
        during.append(evaluations.get_progress("C1"))
        during.append(evaluations.get_progress("another-call"))

    answers = agent_answers(COM, PK)
    answers["communication"] = [LLMRateLimitError("429", retry_after_s=40), COM]
    provider = FakeProvider([precheck_answer()], by_agent=answers)
    monkeypatch.setattr(
        evaluations, "build_llm_client", lambda _: LLMClient(provider, timeout_s=5, sleep=sleep, rate_limit_wait_s=100)
    )
    with http_server(sample_ota_api) as (url, _):
        settings = Settings(
            _env_file=None, llm_provider="gemini", gemini_api_key="x", precheck_max_tool_rounds=0,
            tool_private_hosts=url.removeprefix("http://"),
        )
        monkeypatch.setattr(evaluations, "get_settings", lambda: settings)
        body = {"company_id": "c1", "transcript": TRANSCRIPT.model_dump(mode="json")}
        assert api.post("/evaluations/C1", json=body).status_code == 200

    idle = {"waiting_for_llm_limit": False, "retry_in_s": None}
    assert during == [{"waiting_for_llm_limit": True, "retry_in_s": 41}, idle]
    assert api.get("/evaluations/C1/progress").json() == idle


def post_evaluation(monkeypatch, **sent):
    """The answer, and what the endpoint gave to the evaluation."""
    from app.api import evaluations
    from app.config import Settings
    from tests.evaluation.test_run import TRANSCRIPT

    seen = {}

    async def evaluate(**kwargs):
        seen.update(kwargs)
        return {}

    monkeypatch.setattr(evaluations, "evaluate_call", evaluate)
    monkeypatch.setattr(evaluations, "get_settings", lambda: Settings(_env_file=None, llm_provider="gemini", gemini_api_key="x"))

    body = {"company_id": "c1", "transcript": TRANSCRIPT.model_dump(mode="json"), **sent}
    return client(lambda _: profile()).post("/evaluations/C1", json=body), seen


@pytest.mark.parametrize(("sent", "used"), [({"call_date": "2026-12-01"}, date(2026, 12, 1)), ({"call_date": None}, None), ({}, None)])
def test_the_call_date_reaches_the_evaluation(monkeypatch, sent, used):
    response, seen = post_evaluation(monkeypatch, **sent)
    assert response.status_code == 200
    assert seen["call_date"] == used


@pytest.mark.parametrize(("sent", "used"), [({"call_type": "cancellation"}, "cancellation"), ({"call_type": None}, None), ({}, None)])
def test_the_selected_call_type_reaches_the_evaluation(monkeypatch, sent, used):
    response, seen = post_evaluation(monkeypatch, **sent)
    assert response.status_code == 200
    assert seen["call_type"] == used


def test_an_unknown_call_type_is_refused(monkeypatch):
    response, seen = post_evaluation(monkeypatch, call_type="wrong_number")
    assert response.status_code == 422
    assert seen == {}
