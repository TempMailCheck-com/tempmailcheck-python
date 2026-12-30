"""The synchronous TempMailCheck client, built on ``urllib.request``."""

import builtins
import http.client
import json
import logging
import math
import os
import socket
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from email.utils import parsedate_to_datetime
from typing import Any, Dict, Iterable, Mapping, Optional, Tuple, Type, TypeVar

from ._errors import (
    InvalidKeyError,
    LimitReachedError,
    NetworkError,
    RateLimitedError,
    ServerError,
    TempMailCheckError,
    TimeoutError,
)
from ._models import Account, BulkJob, CheckResult, Decision, DomainResult, _Model
from ._version import __version__

__all__ = ["TempMailCheck", "is_allowed", "DEFAULT_BASE_URL", "DEFAULT_TIMEOUT", "API_KEY_ENV"]

DEFAULT_BASE_URL = "https://api.tempmailcheck.com/v1"
DEFAULT_TIMEOUT = 3.0
API_KEY_ENV = "TEMPMAILCHECK_API_KEY"
DEFAULT_BLOCK_REASON = "Please use a permanent email address."

USER_AGENT = "tempmailcheck-python/{} (Python {}.{})".format(
    __version__, sys.version_info[0], sys.version_info[1]
)

logger = logging.getLogger("tempmailcheck")

_M = TypeVar("_M", bound=_Model)
_TIMEOUT_TYPES = (socket.timeout, builtins.TimeoutError)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Never follow redirects, so the API key is never sent to another host."""

    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


class TempMailCheck:
    """Client for the TempMailCheck API.

    Args:
        api_key: Your API key. Defaults to the ``TEMPMAILCHECK_API_KEY``
            environment variable.
        base_url: API root, without a trailing slash.
        timeout: Seconds to wait for the connection and for each read.

    The client holds no connection state, so one instance can be shared
    across threads.
    """

    def __init__(
        self,
        api_key: Optional[str] = None,
        base_url: str = DEFAULT_BASE_URL,
        timeout: float = DEFAULT_TIMEOUT,
    ) -> None:
        if api_key is None:
            api_key = os.environ.get(API_KEY_ENV)
        self.api_key: Optional[str] = (api_key or "").strip() or None

        base_url = (base_url or "").strip().rstrip("/")
        parts = urllib.parse.urlsplit(base_url)
        if parts.scheme.lower() not in ("http", "https") or not parts.netloc:
            raise ValueError("base_url must be an https:// or http:// URL")
        self.base_url = base_url

        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or timeout <= 0:
            raise ValueError("timeout must be a positive number of seconds")
        self.timeout = float(timeout)

        self._opener = urllib.request.build_opener(_NoRedirect)

    def __repr__(self) -> str:
        return "TempMailCheck(base_url={!r}, timeout={}, api_key={})".format(
            self.base_url, self.timeout, "set" if self.api_key else "missing"
        )

    # Endpoints

    def check(self, email: str) -> CheckResult:
        """Check one email address (``GET /check``).

        An invalid address is a normal result (HTTP 422, ``verdict ==
        "invalid"``, ``is_legit`` False), not an exception.
        """
        _require_str(email, "email")
        status, body = self._request("GET", "/check", query={"email": email}, accept_422=True)
        return _verdict_result(CheckResult, status, body)

    def check_domain(self, domain: str) -> DomainResult:
        """Check a domain without a mailbox (``GET /domain``)."""
        _require_str(domain, "domain")
        status, body = self._request("GET", "/domain", query={"domain": domain}, accept_422=True)
        return _verdict_result(DomainResult, status, body)

    def bulk(self, emails: Iterable[str]) -> BulkJob:
        """Queue a bulk job (``POST /bulk``, Pro and Premium).

        Poll it with :meth:`bulk_status` until ``job.done``.
        """
        if isinstance(emails, (str, bytes)):
            raise TypeError("emails must be a list of addresses, not a single string")
        email_list = list(emails)
        for item in email_list:
            _require_str(item, "each email")
        status, body = self._request("POST", "/bulk", payload={"emails": email_list})
        return _build(BulkJob, status, body)

    def bulk_status(self, job_id: str) -> BulkJob:
        """Fetch a bulk job and, once completed, its results (``GET /bulk/{job_id}``)."""
        _require_str(job_id, "job_id")
        path = "/bulk/" + urllib.parse.quote(job_id, safe="")
        status, body = self._request("GET", path)
        return _build(BulkJob, status, body)

    def account(self) -> Account:
        """Plan, usage and credits left (``GET /account``). Doesn't use a check."""
        status, body = self._request("GET", "/account")
        return _build(Account, status, body)

    # Fail-open helper

    def is_allowed(self, email: str) -> Decision:
        """Decide whether to accept an email address, failing open.

        Blocks only when the API answers ``is_legit: false`` (invalid,
        disposable or undeliverable). Any failure (timeout, network error,
        401, 402, 429, 5xx or an unexpected response) lets the address through,
        with the error in ``decision.error``, so a problem on our side never
        blocks a real user.
        """
        try:
            result = self.check(email)
        except TempMailCheckError as exc:
            logger.warning("TempMailCheck check failed, allowing the email: %s", exc)
            return Decision(allowed=True, reason=None, result=None, error=exc)
        if result.is_legit is False:
            return Decision(allowed=False, reason=result.reason or DEFAULT_BLOCK_REASON, result=result)
        return Decision(allowed=True, reason=result.reason, result=result)

    # Transport

    def _request(
        self,
        method: str,
        path: str,
        query: Optional[Mapping[str, str]] = None,
        payload: Optional[Dict[str, Any]] = None,
        accept_422: bool = False,
    ) -> Tuple[int, Dict[str, Any]]:
        if not self.api_key:
            raise InvalidKeyError(
                "No API key. Pass api_key=... or set the {} environment variable.".format(API_KEY_ENV)
            )
        if not all(32 < ord(char) < 127 for char in self.api_key):
            raise InvalidKeyError("The API key contains spaces or characters that can't be sent in a header.")

        url = self.base_url + path
        if query:
            url += "?" + urllib.parse.urlencode(query)
        headers = {
            "X-API-Key": self.api_key,
            "Accept": "application/json",
            "User-Agent": USER_AGENT,
        }
        data = None
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(url, data=data, headers=headers, method=method)

        try:
            try:
                with self._opener.open(request, timeout=self.timeout) as response:
                    status = response.status
                    resp_headers = response.headers
                    raw = response.read()
            except urllib.error.HTTPError as exc:
                status = exc.code
                resp_headers = exc.headers
                try:
                    raw = exc.read()
                finally:
                    exc.close()
        except urllib.error.URLError as exc:
            if isinstance(exc.reason, _TIMEOUT_TYPES):
                raise TimeoutError(_timeout_message(self.timeout)) from exc
            raise NetworkError("Could not reach the TempMailCheck API: {}".format(exc.reason)) from exc
        except _TIMEOUT_TYPES as exc:
            raise TimeoutError(_timeout_message(self.timeout)) from exc
        except (OSError, http.client.HTTPException) as exc:
            raise NetworkError("Connection to the TempMailCheck API failed: {!r}".format(exc)) from exc
        except ValueError as exc:  # the request couldn't be built or sent
            raise TempMailCheckError("Could not send the request: {}".format(exc)) from exc

        body = _decode_json(raw)
        if 200 <= status < 300 or (accept_422 and status == 422):
            if body is None:
                raise TempMailCheckError("The API returned a response that isn't a JSON object.", status)
            return status, body
        raise _error_for_status(status, body, resp_headers)


def is_allowed(
    email: str,
    api_key: Optional[str] = None,
    base_url: str = DEFAULT_BASE_URL,
    timeout: float = DEFAULT_TIMEOUT,
) -> Decision:
    """Shortcut for ``TempMailCheck(api_key, base_url, timeout).is_allowed(email)``."""
    return TempMailCheck(api_key=api_key, base_url=base_url, timeout=timeout).is_allowed(email)


# Helpers


def _require_str(value: Any, name: str) -> None:
    if not isinstance(value, str):
        raise TypeError("{} must be a string, not {}".format(name, type(value).__name__))


def _timeout_message(timeout: float) -> str:
    return "The TempMailCheck API did not answer within {:g} seconds.".format(timeout)


def _decode_json(raw: bytes) -> Optional[Dict[str, Any]]:
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _build(cls: Type[_M], status: int, body: Mapping[str, Any]) -> _M:
    try:
        return cls.from_dict(body)
    except (ValueError, TypeError) as exc:
        raise TempMailCheckError(
            "Unexpected response from the API: {}".format(exc), status, dict(body)
        ) from exc


_V = TypeVar("_V", CheckResult, DomainResult)


def _verdict_result(cls: Type[_V], status: int, body: Dict[str, Any]) -> _V:
    if status == 422 and "is_legit" not in body:
        # Some 422s ("Invalid domain format.", "Email address too long.") carry
        # only an error message. Report them like the documented invalid verdict.
        filled = dict(body)
        filled.update(is_legit=False, verdict="invalid")
        filled.setdefault("reason", body.get("error") or "Not a valid format.")
        filled.setdefault("flags", ["invalid_syntax"])
        result = _build(cls, status, filled)
        result.raw = dict(body)
        return result
    return _build(cls, status, body)


def _error_for_status(
    status: int, body: Optional[Dict[str, Any]], headers: Any
) -> TempMailCheckError:
    message = body.get("error") if body else None
    if not isinstance(message, str) or not message:
        message = http.client.responses.get(status, "Unexpected response")
    if status == 401:
        return InvalidKeyError(message, status, body)
    if status == 402:
        return LimitReachedError(message, status, body)
    if status == 429:
        return RateLimitedError(message, status, body, retry_after=_retry_after(headers, body))
    if status >= 500:
        return ServerError(message, status, body)
    if 300 <= status < 400:
        location = headers.get("Location") if headers is not None else None
        message = "The API redirected to {} and redirects aren't followed; check base_url.".format(
            location or "another URL"
        )
    return TempMailCheckError(message, status, body)


def _retry_after(headers: Any, body: Optional[Dict[str, Any]]) -> Optional[float]:
    value = headers.get("Retry-After") if headers is not None else None
    if value:
        seconds = _parse_retry_after(value.strip())
        if seconds is not None:
            return seconds
    number = body.get("retry_after") if body else None
    if isinstance(number, (int, float)) and not isinstance(number, bool):
        if math.isfinite(number) and number >= 0:
            return float(number)
    return None


def _parse_retry_after(value: str) -> Optional[float]:
    try:
        seconds = float(value)
    except ValueError:
        pass
    else:
        return max(0.0, seconds) if math.isfinite(seconds) else None
    try:
        when = parsedate_to_datetime(value)
    except (TypeError, ValueError, IndexError):
        return None
    if when is None:
        return None
    return max(0.0, when.timestamp() - time.time())
