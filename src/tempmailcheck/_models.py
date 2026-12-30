"""Typed results returned by the client.

Each result keeps the full JSON body in ``.raw``. Fields this version doesn't
know about yet go into ``.extra``, so a newer API never breaks an older client.
"""

import dataclasses
from dataclasses import dataclass, field
from typing import Any, Dict, List, Mapping, Optional, Type, TypeVar

from ._errors import TempMailCheckError

__all__ = ["CheckResult", "DomainResult", "BulkJob", "Account", "Decision"]

_M = TypeVar("_M", bound="_Model")


class _Model:
    raw: Dict[str, Any]
    extra: Dict[str, Any]

    @classmethod
    def from_dict(cls: Type[_M], data: Mapping[str, Any]) -> _M:
        """Build a result from a JSON body.

        Known fields become attributes, unknown ones go into ``extra`` and
        ``raw`` keeps a copy of everything. Raises ``ValueError`` when a
        required field is missing or has the wrong type.
        """
        if not isinstance(data, Mapping):
            raise ValueError("expected a JSON object, got {}".format(type(data).__name__))
        names = {f.name for f in dataclasses.fields(cls) if f.name not in ("raw", "extra")}  # type: ignore[arg-type]
        missing = [
            f.name
            for f in dataclasses.fields(cls)  # type: ignore[arg-type]
            if f.default is dataclasses.MISSING
            and f.default_factory is dataclasses.MISSING
            and data.get(f.name) is None
        ]
        if missing:
            raise ValueError("missing field(s): " + ", ".join(missing))
        known = {k: v for k, v in data.items() if k in names}
        extra = {k: v for k, v in data.items() if k not in names}
        obj = cls(**known, raw=dict(data), extra=extra)  # type: ignore[call-arg]
        obj._validate()
        return obj

    def _validate(self) -> None:
        pass

    def get(self, key: str, default: Any = None) -> Any:
        """Read any field from the raw JSON body, known or not."""
        return self.raw.get(key, default)


class _VerdictModel(_Model):
    is_legit: bool
    flags: List[str]

    def _validate(self) -> None:
        if not isinstance(self.is_legit, bool):
            raise ValueError("is_legit must be a boolean")
        if self.flags is None:
            self.flags = []


@dataclass
class CheckResult(_VerdictModel):
    """Result of ``GET /check``, and of each address in a bulk job.

    ``is_legit`` is ``False`` for invalid, disposable and undeliverable
    addresses. ``verdict`` is one of ``legit``, ``risky``, ``disposable``,
    ``undeliverable`` or ``invalid``. ``reason`` is safe to show to users.
    Fields marked Pro or Premium are ``None`` on lower plans.
    """

    is_legit: bool
    verdict: str
    reason: str
    email: Optional[str] = None
    domain: Optional[str] = None
    flags: List[str] = field(default_factory=list)
    valid_syntax: Optional[bool] = None
    disposable: Optional[bool] = None
    free_provider: Optional[bool] = None
    privacy_relay: Optional[bool] = None
    relay_service: Optional[str] = None
    has_mx: Optional[bool] = None
    score: Optional[float] = None
    credits_remaining: Optional[int] = None
    ms: Optional[int] = None
    # Pro and Premium
    normalized_email: Optional[str] = None
    mx_records: Optional[List[Dict[str, Any]]] = None
    mx_provider: Optional[str] = None
    mx_provider_grade: Optional[str] = None
    role_account: Optional[bool] = None
    domain_age_days: Optional[int] = None
    random_address: Optional[bool] = None
    did_you_mean: Optional[str] = None
    # Premium
    risk_score: Optional[float] = None
    risk_level: Optional[str] = None
    # HTTP status echoed in the body, and the error text of a 422
    status: Optional[int] = None
    error: Optional[str] = None
    raw: Dict[str, Any] = field(default_factory=dict, repr=False, compare=False)
    extra: Dict[str, Any] = field(default_factory=dict, repr=False, compare=False)


@dataclass
class DomainResult(_VerdictModel):
    """Result of ``GET /domain``."""

    is_legit: bool
    verdict: str
    reason: str
    domain: Optional[str] = None
    flags: List[str] = field(default_factory=list)
    disposable: Optional[bool] = None
    free_provider: Optional[bool] = None
    privacy_relay: Optional[bool] = None
    relay_service: Optional[str] = None
    has_mx: Optional[bool] = None
    domain_age_days: Optional[int] = None  # Pro and Premium
    credits_remaining: Optional[int] = None
    ms: Optional[int] = None
    status: Optional[int] = None
    error: Optional[str] = None
    raw: Dict[str, Any] = field(default_factory=dict, repr=False, compare=False)
    extra: Dict[str, Any] = field(default_factory=dict, repr=False, compare=False)


@dataclass
class BulkJob(_Model):
    """A bulk job, as returned by ``POST /bulk`` and ``GET /bulk/{job_id}``.

    ``job_status`` is ``pending``, ``processing``, ``completed`` or
    ``failed``. ``results`` is empty until the job is completed.
    """

    job_id: str
    job_status: str
    total: Optional[int] = None
    processed: Optional[int] = None
    estimated_seconds: Optional[int] = None
    poll_url: Optional[str] = None
    results: List[CheckResult] = field(default_factory=list)
    status: Optional[int] = None
    raw: Dict[str, Any] = field(default_factory=dict, repr=False, compare=False)
    extra: Dict[str, Any] = field(default_factory=dict, repr=False, compare=False)

    @property
    def done(self) -> bool:
        """True once the job is ``completed`` or ``failed``."""
        return self.job_status in ("completed", "failed")

    def _validate(self) -> None:
        items = self.results if self.results is not None else []
        if not isinstance(items, list):
            raise ValueError("results must be a list")
        self.results = [r if isinstance(r, CheckResult) else CheckResult.from_dict(r) for r in items]


@dataclass
class Account(_Model):
    """Plan and usage, from ``GET /account``. Doesn't use a check."""

    plan: str
    credits_remaining: int
    requests_today: Optional[int] = None
    requests_month: Optional[int] = None
    daily_limit: Optional[int] = None
    monthly_limit: Optional[int] = None
    rate_limit_per_second: Optional[int] = None
    status: Optional[int] = None
    raw: Dict[str, Any] = field(default_factory=dict, repr=False, compare=False)
    extra: Dict[str, Any] = field(default_factory=dict, repr=False, compare=False)


@dataclass
class Decision:
    """Answer from :meth:`TempMailCheck.is_allowed`.

    Attributes:
        allowed: ``False`` only when the API said ``is_legit: false``.
        reason: The API's reason, safe to show to users. ``None`` when the
            check failed and the address was let through.
        result: The full :class:`CheckResult`, or ``None`` if the check failed.
        error: The error that made the check fail open, or ``None``.
    """

    allowed: bool
    reason: Optional[str] = None
    result: Optional[CheckResult] = None
    error: Optional[TempMailCheckError] = None

    @property
    def checked(self) -> bool:
        """True when the answer came from the API (worth caching)."""
        return self.result is not None
