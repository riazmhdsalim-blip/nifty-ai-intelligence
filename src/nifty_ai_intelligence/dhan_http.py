"""Tiny standard-library HTTP client for the Dhan Cloud runtime.

The Dhan Cloud dependency scanner may reject otherwise common third-party HTTP
libraries. Dhan adapters only need simple GET/JSON POST requests, so this
module uses urllib from Python's standard library and exposes a requests-like
response shape for test injection. It deliberately adds no dependency.
"""
from __future__ import annotations

import json
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


class DhanHTTPError(RuntimeError):
    """Transport or HTTP status error while calling a Dhan read-only endpoint."""


class DhanHTTPResponse:
    def __init__(self, status_code: int, content: bytes):
        self.status_code = int(status_code)
        self.content = content

    @property
    def text(self) -> str:
        return self.content.decode("utf-8", errors="replace")

    def json(self) -> Any:
        return json.loads(self.content.decode("utf-8"))

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise DhanHTTPError(f"HTTP {self.status_code} from Dhan data endpoint")


class DhanHTTPSession:
    """Minimal synchronous GET/POST client using only Python standard library."""

    @staticmethod
    def _request(
        method: str,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        body: bytes | None = None,
        timeout: float = 15,
    ) -> DhanHTTPResponse:
        request = Request(url, data=body, headers=headers or {}, method=method)
        try:
            with urlopen(request, timeout=timeout) as response:
                return DhanHTTPResponse(response.status, response.read())
        except HTTPError as exc:
            # Preserve status for explicit 401/403 handling in the callers.
            return DhanHTTPResponse(exc.code, exc.read())
        except (URLError, TimeoutError, OSError) as exc:
            raise DhanHTTPError(f"Dhan HTTP {method} request failed: {type(exc).__name__}") from exc

    def get(
        self,
        url: str,
        *,
        timeout: float = 15,
        headers: dict[str, str] | None = None,
        params: dict[str, Any] | None = None,
    ) -> DhanHTTPResponse:
        if params:
            query = urlencode(params, doseq=True)
            url = f"{url}{'&' if '?' in url else '?'}{query}"
        return self._request("GET", url, headers=headers, timeout=timeout)

    def post(
        self,
        url: str,
        *,
        json: Any = None,
        timeout: float = 15,
        headers: dict[str, str] | None = None,
    ) -> DhanHTTPResponse:
        request_headers = dict(headers or {})
        body = None
        if json is not None:
            body = __import__("json").dumps(json, separators=(",", ":")).encode("utf-8")
            request_headers.setdefault("Content-Type", "application/json")
        return self._request("POST", url, headers=request_headers, body=body, timeout=timeout)
