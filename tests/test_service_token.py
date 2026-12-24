"""Only Admin-Backend may call the evaluation endpoints (SCRUM-113)."""

import logging

import pytest
from fastapi.testclient import TestClient

from app.api import evaluations
from app.config import Settings
from app.main import create_app
from tests.support import SERVICE_TOKEN

CORRELATION_ID = "7a4f5df1-7d9c-4a5e-9e0f-0d9a0f3b2c11"
ENDPOINTS = ["/evaluations/C1", "/evaluations/C1/aggregate"]


def client(token: str | None = SERVICE_TOKEN) -> TestClient:
    return TestClient(create_app(lambda: Settings(_env_file=None, service_token=token)))


@pytest.fixture(autouse=True)
def no_llm(monkeypatch):
    def refuse(_):
        raise AssertionError("a rejected request must not reach the LLM")

    monkeypatch.setattr(evaluations, "build_llm_client", refuse)


@pytest.mark.parametrize("url", ENDPOINTS)
@pytest.mark.parametrize("headers", [{}, {"X-Service-Token": ""}, {"X-Service-Token": "wrong"}, {"X-Service-Token": "ş".encode()}])
def test_a_request_without_the_token_is_rejected_and_logged(url, headers, caplog):
    with caplog.at_level(logging.WARNING, logger="app.api"):
        response = client().post(url, headers={**headers, "X-Correlation-ID": CORRELATION_ID}, json={"company_id": "c1"})

    assert response.status_code == 401
    assert f"correlation_id={CORRELATION_ID}" in caplog.text
    assert "status=401" in caplog.text
    assert "wrong" not in caplog.text


def test_the_token_is_checked_before_the_body_is_read(caplog):
    """A body that is not JSON must not get past the check as a 422."""
    assert client().post(ENDPOINTS[0], content=b"{").status_code == 401


def test_a_service_without_a_token_answers_nobody():
    api = client(token=None)
    assert api.post(ENDPOINTS[0], headers={"X-Service-Token": ""}, json={}).status_code == 503


def test_the_right_token_reaches_the_endpoint():
    response = client().post(ENDPOINTS[0], headers={"X-Service-Token": SERVICE_TOKEN}, json={})
    assert response.status_code == 422  # the endpoint itself asks for the missing fields


def test_health_needs_no_token():
    assert client(token=None).get("/health").status_code == 200


def test_a_new_path_is_protected_by_default():
    assert client().get("/something-new").status_code == 401


def test_a_correlation_id_that_is_not_a_uuid_is_not_copied_to_the_log(caplog):
    with caplog.at_level(logging.WARNING, logger="app.api"):
        client().post(ENDPOINTS[0], headers={"X-Correlation-ID": "Ayse 0532"}, json={})
    assert "Ayse" not in caplog.text
    assert "correlation_id=-" in caplog.text


def test_progress_needs_the_token():
    assert client().get("/evaluations/C1/progress").status_code == 401
