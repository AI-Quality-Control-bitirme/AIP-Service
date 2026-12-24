"""One GET request that returns a JSON object. Used for the Admin and company catalog services.

The standard library is enough for two read-only calls. It blocks, so the request runs in a
thread and the service keeps answering during an evaluation.
"""

import asyncio
import json
from http.client import HTTPConnection, HTTPSConnection
from ipaddress import ip_address
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import HTTPHandler, HTTPRedirectHandler, HTTPSHandler, OpenerDirector, Request, build_opener


class HttpStatusError(Exception):
    """The service answered with an error status. `detail` is its message, or None."""

    def __init__(self, status: int, detail: str | None) -> None:
        super().__init__(f"HTTP {status}")
        self.status = status
        self.detail = detail


class HttpUnavailableError(Exception):
    """No usable answer: connection error, timeout or a body that is not a JSON object."""


class _NoRedirect(HTTPRedirectHandler):
    """A redirect could carry the service token, or the request, to another host."""

    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


class PrivateAddressError(OSError):
    """The host is inside our own network (or this computer)."""


def _require_public(connection: HTTPConnection) -> None:
    # The address of the open connection, not of a separate DNS lookup, which could differ.
    address = ip_address(connection.sock.getpeername()[0].partition("%")[0])
    if not (getattr(address, "ipv4_mapped", None) or address).is_global:
        connection.close()
        raise PrivateAddressError("private address")


class _PublicHTTPConnection(HTTPConnection):
    def connect(self) -> None:
        super().connect()
        _require_public(self)


class _PublicHTTPSConnection(HTTPSConnection):
    def connect(self) -> None:
        super().connect()
        _require_public(self)


class _PublicHTTPHandler(HTTPHandler):
    def http_open(self, req: Request) -> Any:
        return self.do_open(_PublicHTTPConnection, req)


class _PublicHTTPSHandler(HTTPSHandler):
    def https_open(self, req: Request) -> Any:
        return self.do_open(_PublicHTTPSConnection, req, context=self._context)


_opener = build_opener(_NoRedirect)
_public_opener = build_opener(_NoRedirect, _PublicHTTPHandler, _PublicHTTPSHandler)


async def get_json(
    url: str, *, headers: dict[str, str] | None = None, timeout_s: float = 10, public_only: bool = False
) -> dict[str, Any]:
    """`public_only`: for an address a customer typed. It must not reach our internal services."""
    opener = _public_opener if public_only else _opener
    return await asyncio.to_thread(_get, opener, url, headers or {}, timeout_s)


def _get(opener: OpenerDirector, url: str, headers: dict[str, str], timeout_s: float) -> dict[str, Any]:
    try:
        with opener.open(Request(url, headers=headers), timeout=timeout_s) as response:
            body = json.loads(response.read())
    except HTTPError as exc:
        raise HttpStatusError(exc.code, _detail(exc)) from None
    except (URLError, OSError) as exc:
        reason = getattr(exc, "reason", None)
        raise HttpUnavailableError(type(reason if isinstance(reason, OSError) else exc).__name__) from None
    except ValueError:
        raise HttpUnavailableError("the answer is not JSON") from None
    if not isinstance(body, dict):
        raise HttpUnavailableError("the answer is not a JSON object")
    return body


def _detail(exc: HTTPError) -> str | None:
    try:
        detail = json.loads(exc.read())["detail"]
    except (ValueError, KeyError, TypeError, OSError):
        return None
    return detail if isinstance(detail, str) else None
