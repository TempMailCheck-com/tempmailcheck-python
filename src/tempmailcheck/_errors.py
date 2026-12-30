"""Exceptions raised by the TempMailCheck client.

Every exception derives from :class:`TempMailCheckError`, so one ``except``
clause catches them all. A 422 (invalid address) is *not* an error: it comes
back as a normal result with ``verdict == "invalid"``.
"""

from typing import Any, Dict, Optional

__all__ = [
    "TempMailCheckError",
    "InvalidKeyError",
    "LimitReachedError",
    "RateLimitedError",
    "ServerError",
    "NetworkError",
    "TimeoutError",
]


class TempMailCheckError(Exception):
    """Base class for every error raised by this package.

    Attributes:
        message: What went wrong. The API's ``error`` field when it sent one.
        status: The HTTP status code, or ``None`` when no response arrived.
        body: The parsed JSON error body, or ``None``.
    """

    def __init__(
        self,
        message: str,
        status: Optional[int] = None,
        body: Optional[Dict[str, Any]] = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.status = status
        self.body = body

    def __str__(self) -> str:
        if self.status is not None:
            return "{} (HTTP {})".format(self.message, self.status)
        return self.message


class InvalidKeyError(TempMailCheckError):
    """401: the API key is missing, malformed or revoked.

    Also raised without a request when no key was given and
    ``TEMPMAILCHECK_API_KEY`` is not set.
    """


class LimitReachedError(TempMailCheckError):
    """402: daily or monthly limit reached, not enough credits for a bulk
    batch, or the endpoint needs a higher plan."""


class RateLimitedError(TempMailCheckError):
    """429: too many requests per second.

    Attributes:
        retry_after: Seconds to wait before retrying, from the ``Retry-After``
            header or the body's ``retry_after`` field. ``None`` if neither
            was sent.
    """

    def __init__(
        self,
        message: str,
        status: Optional[int] = 429,
        body: Optional[Dict[str, Any]] = None,
        retry_after: Optional[float] = None,
    ) -> None:
        super().__init__(message, status, body)
        self.retry_after = retry_after


class ServerError(TempMailCheckError):
    """5xx: the API or a proxy in front of it failed."""


class NetworkError(TempMailCheckError):
    """No HTTP response: DNS failure, refused or reset connection, TLS error."""


class TimeoutError(NetworkError):  # noqa: A001 (shadows the builtin on purpose)
    """No response within the client's ``timeout``.

    A subclass of :class:`NetworkError`, so ``except NetworkError`` covers both.
    Import it qualified (``tempmailcheck.TimeoutError``) to avoid shadowing
    Python's built-in ``TimeoutError``.
    """
