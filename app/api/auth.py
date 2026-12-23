"""Only Admin-Backend may call this service (SCRUM-113).

A middleware, not a route dependency: it answers before the body is read, and a new endpoint is
protected without anyone having to remember it.
"""

import hmac
import logging
from collections.abc import Awaitable, Callable
from uuid import UUID

from fastapi import Request, Response
from fastapi.responses import JSONResponse

from app.config import Settings

logger = logging.getLogger("app.api")

TOKEN_HEADER = "X-Service-Token"
CORRELATION_HEADER = "X-Correlation-ID"
# The health check of the container, and the API documentation, which holds no data.
PUBLIC_PATHS = frozenset({"/health", "/docs", "/docs/oauth2-redirect", "/redoc", "/openapi.json"})

CallNext = Callable[[Request], Awaitable[Response]]


def service_token_check(load_settings: Callable[[], Settings]) -> Callable[[Request, CallNext], Awaitable[Response]]:
    async def check(request: Request, call_next: CallNext) -> Response:
        if request.url.path in PUBLIC_PATHS:
            return await call_next(request)
        token = load_settings().service_token
        if token is None:
            return _reject(request, 503, "SERVICE_TOKEN is not configured")
        # Compared as bytes: compare_digest refuses non-ASCII text.
        given = request.headers.get(TOKEN_HEADER, "").encode()
        if not hmac.compare_digest(given, token.get_secret_value().encode()):
            return _reject(request, 401, "Invalid service token")
        return await call_next(request)

    return check


def _reject(request: Request, status: int, detail: str) -> Response:
    logger.warning(
        "request rejected status=%d method=%s path=%r correlation_id=%s",
        status, request.method, request.url.path, _correlation_id(request),
    )
    return JSONResponse({"detail": detail}, status_code=status)


def _correlation_id(request: Request) -> str:
    """The sender is not trusted yet, so only a real UUID is written to the log."""
    try:
        return str(UUID(request.headers.get(CORRELATION_HEADER, "")))
    except ValueError:
        return "-"
