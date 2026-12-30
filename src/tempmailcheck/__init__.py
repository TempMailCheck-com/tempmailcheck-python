"""Official Python client for the TempMailCheck disposable email detection API.

    from tempmailcheck import TempMailCheck

    tmc = TempMailCheck()  # reads TEMPMAILCHECK_API_KEY
    decision = tmc.is_allowed("jane@mailinator.com")
    if not decision.allowed:
        print(decision.reason)

Docs: https://tempmailcheck.com/docs
"""

from ._async import AsyncTempMailCheck
from ._client import API_KEY_ENV, DEFAULT_BASE_URL, DEFAULT_TIMEOUT, TempMailCheck, is_allowed
from ._errors import (
    InvalidKeyError,
    LimitReachedError,
    NetworkError,
    RateLimitedError,
    ServerError,
    TempMailCheckError,
    TimeoutError,
)
from ._models import Account, BulkJob, CheckResult, Decision, DomainResult
from ._version import __version__

__all__ = [
    "TempMailCheck",
    "AsyncTempMailCheck",
    "is_allowed",
    "CheckResult",
    "DomainResult",
    "BulkJob",
    "Account",
    "Decision",
    "TempMailCheckError",
    "InvalidKeyError",
    "LimitReachedError",
    "RateLimitedError",
    "ServerError",
    "NetworkError",
    "TimeoutError",
    "API_KEY_ENV",
    "DEFAULT_BASE_URL",
    "DEFAULT_TIMEOUT",
    "__version__",
]
