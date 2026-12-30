"""Django integration: a validator that rejects disposable email addresses.

    from tempmailcheck.django import validate_not_disposable

    email = forms.EmailField(validators=[validate_not_disposable])
    email = models.EmailField(validators=[validate_not_disposable])
    email = serializers.EmailField(validators=[validate_not_disposable])

Settings (all optional):

- ``TEMPMAILCHECK_API_KEY``: your key. Defaults to the environment variable
  of the same name.
- ``TEMPMAILCHECK_TIMEOUT``: seconds, default 3.
- ``TEMPMAILCHECK_CACHE``: cache alias for API answers, default
  ``"default"``. ``None`` turns caching off.
- ``TEMPMAILCHECK_CACHE_TIMEOUT``: seconds to keep an answer, default 600.
- ``TEMPMAILCHECK_BASE_URL``: API root, for tests or a proxy.

The validator fails open: if the API can't answer, the address is accepted
and a warning is logged.
"""

import hashlib
import logging
from typing import Any, Dict, Optional

try:
    from django.conf import settings
    from django.core.exceptions import ValidationError
except ImportError as exc:  # pragma: no cover - exercised in a subprocess test
    raise ImportError(
        "tempmailcheck.django needs Django. Install it with: pip install tempmailcheck[django]"
    ) from exc

from ._client import DEFAULT_BASE_URL, DEFAULT_BLOCK_REASON, DEFAULT_TIMEOUT, TempMailCheck

__all__ = ["validate_not_disposable"]

logger = logging.getLogger("tempmailcheck")

CACHE_KEY_PREFIX = "tempmailcheck:v1:"
DEFAULT_CACHE_TIMEOUT = 600


def validate_not_disposable(value: Any) -> None:
    """Raise ``ValidationError`` when TempMailCheck says ``is_legit`` is false.

    The message is the API's ``reason`` (for example "mailinator.com is a
    disposable (temporary) email provider."), with code ``"disposable_email"``.
    Real answers are cached per address; fail-open answers never are.
    """
    email = str(value).strip() if value is not None else ""
    if not email:
        return

    cache = _cache()
    key = CACHE_KEY_PREFIX + hashlib.sha256(email.lower().encode("utf-8")).hexdigest()
    answer = _cache_get(cache, key)
    if answer is None:
        decision = _client().is_allowed(email)
        if decision.result is None:
            return  # the API couldn't answer: fail open, don't cache
        answer = {"is_legit": decision.result.is_legit, "reason": decision.result.reason}
        _cache_set(cache, key, answer)

    if answer.get("is_legit") is False:
        raise ValidationError(answer.get("reason") or DEFAULT_BLOCK_REASON, code="disposable_email")


def _client() -> TempMailCheck:
    return TempMailCheck(
        api_key=getattr(settings, "TEMPMAILCHECK_API_KEY", None),
        base_url=getattr(settings, "TEMPMAILCHECK_BASE_URL", None) or DEFAULT_BASE_URL,
        timeout=getattr(settings, "TEMPMAILCHECK_TIMEOUT", None) or DEFAULT_TIMEOUT,
    )


def _cache() -> Optional[Any]:
    alias = getattr(settings, "TEMPMAILCHECK_CACHE", "default")
    if not alias:
        return None
    try:
        from django.core.cache import caches

        return caches[alias]
    except Exception as exc:  # misconfigured cache: work without one
        logger.warning("TempMailCheck: cache %r unavailable, not caching: %s", alias, exc)
        return None


def _cache_get(cache: Optional[Any], key: str) -> Optional[Dict[str, Any]]:
    if cache is None:
        return None
    try:
        answer = cache.get(key)
    except Exception as exc:  # a cache outage must not block signups
        logger.warning("TempMailCheck: cache read failed: %s", exc)
        return None
    return answer if isinstance(answer, dict) and "is_legit" in answer else None


def _cache_set(cache: Optional[Any], key: str, answer: Dict[str, Any]) -> None:
    if cache is None:
        return
    timeout = getattr(settings, "TEMPMAILCHECK_CACHE_TIMEOUT", DEFAULT_CACHE_TIMEOUT)
    try:
        cache.set(key, answer, timeout)
    except Exception as exc:
        logger.warning("TempMailCheck: cache write failed: %s", exc)
