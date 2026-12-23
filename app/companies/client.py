"""Reads one company's settings from Admin-Backend. Nothing is cached: every evaluation asks once."""

import asyncio
import logging
from urllib.parse import quote

from app.companies.errors import CompanyConfigError, SettingsUnavailableError, UnknownCompanyError
from app.companies.profile import CompanyProfile, build_profile
from app.config import Settings
from app.http_json import HttpStatusError, HttpUnavailableError, get_json

logger = logging.getLogger("app.companies")

MAX_TRIES = 3
RETRY_WAIT_S = 0.5


async def fetch_profile(settings: Settings, company_id: str) -> CompanyProfile:
    if not settings.admin_service_url or settings.service_token is None:
        raise SettingsUnavailableError("ADMIN_SERVICE_URL and SERVICE_TOKEN are required to read company settings")
    url = (
        f"{settings.admin_service_url.rstrip('/')}/internal/companies/"
        f"{quote(company_id, safe='')}/evaluation-config"
    )
    headers = {"X-Service-Token": settings.service_token.get_secret_value()}
    for attempt in range(1, MAX_TRIES + 1):
        try:
            data = await get_json(url, headers=headers)
            break
        except HttpStatusError as exc:
            if exc.status in (404, 422):  # 422: the ID is not a UUID, so no company can have it
                raise UnknownCompanyError(f"unknown company_id {company_id!r}") from None
            problem = f"HTTP {exc.status}"
            retry = exc.status >= 500
        except HttpUnavailableError as exc:
            problem, retry = str(exc), True
        logger.warning("company settings failed attempt=%d reason=%s", attempt, problem)
        if not retry or attempt == MAX_TRIES:
            raise SettingsUnavailableError(f"Admin Service gave no company settings: {problem}")
        await asyncio.sleep(RETRY_WAIT_S * attempt)
    profile = build_profile(data)
    if profile.company_id != company_id:
        raise CompanyConfigError("Admin Service answered with the settings of another company")
    return profile
