"""The Admin settings client against a real local HTTP server."""

import pytest

from app.companies import CompanyConfigError, SettingsUnavailableError, UnknownCompanyError, fetch_profile
from app.config import Settings
from tests.support import company_settings, http_server

pytestmark = pytest.mark.anyio
TOKEN = "service-token-for-tests-0123456789"
COMPANY = "11111111-1111-1111-1111-111111111111"


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch):
    monkeypatch.setattr("app.companies.client.RETRY_WAIT_S", 0)


def settings(url, token=TOKEN) -> Settings:
    return Settings(_env_file=None, admin_service_url=url, service_token=token)


async def test_reads_the_company_settings_with_the_service_token():
    with http_server(lambda path, headers: (200, company_settings())) as (url, requests):
        profile = await fetch_profile(settings(url), COMPANY)

    assert profile.company_name == "Ege Mavi Seyahat"
    [(path, headers)] = requests
    assert path == f"/internal/companies/{COMPANY}/evaluation-config"
    assert headers["x-service-token"] == TOKEN


async def test_unknown_company_is_not_retried():
    with http_server(lambda path, headers: (404, {"detail": "Company not found"})) as (url, requests):
        with pytest.raises(UnknownCompanyError):
            await fetch_profile(settings(url), COMPANY)
    assert len(requests) == 1


async def test_a_temporary_failure_is_retried():
    answers = [(503, {}), (502, {}), (200, company_settings())]
    with http_server(lambda path, headers: answers.pop(0)) as (url, requests):
        await fetch_profile(settings(url), COMPANY)
    assert len(requests) == 3


async def test_gives_up_after_three_tries():
    with http_server(lambda path, headers: (500, {})) as (url, requests):
        with pytest.raises(SettingsUnavailableError):
            await fetch_profile(settings(url), COMPANY)
    assert len(requests) == 3


async def test_unreachable_admin_is_unavailable():
    with http_server(lambda path, headers: (200, {})) as (url, _):
        pass
    with pytest.raises(SettingsUnavailableError):
        await fetch_profile(settings(url), COMPANY)


async def test_refused_token_is_not_retried_and_not_in_the_message():
    with http_server(lambda path, headers: (401, {"detail": "Invalid service token"})) as (url, requests):
        with pytest.raises(SettingsUnavailableError) as error:
            await fetch_profile(settings(url), COMPANY)
    assert len(requests) == 1
    assert TOKEN not in str(error.value)


async def test_the_token_does_not_follow_a_redirect():
    with http_server(lambda path, headers: (200, company_settings())) as (other, other_requests):
        with http_server(lambda path, headers: (302, other)) as (url, _):
            with pytest.raises(SettingsUnavailableError):
                await fetch_profile(settings(url), COMPANY)
    assert other_requests == []


@pytest.mark.parametrize(("url", "token"), [(None, TOKEN), ("http://admin.test", None)])
async def test_missing_configuration_is_unavailable(url, token):
    with pytest.raises(SettingsUnavailableError, match="ADMIN_SERVICE_URL and SERVICE_TOKEN"):
        await fetch_profile(settings(url, token), COMPANY)


async def test_settings_of_another_company_are_refused():
    with http_server(lambda path, headers: (200, company_settings(company_id="other"))) as (url, _):
        with pytest.raises(CompanyConfigError, match="another company"):
            await fetch_profile(settings(url), COMPANY)


async def test_company_id_cannot_change_the_path():
    with http_server(lambda path, headers: (404, {})) as (url, requests):
        with pytest.raises(UnknownCompanyError):
            await fetch_profile(settings(url), "../../evaluation/agents?x=")
    assert requests[0][0] == "/internal/companies/..%2F..%2Fevaluation%2Fagents%3Fx%3D/evaluation-config"
