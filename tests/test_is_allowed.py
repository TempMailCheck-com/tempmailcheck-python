import logging

import pytest

import tempmailcheck
from tempmailcheck import (
    Decision,
    InvalidKeyError,
    LimitReachedError,
    NetworkError,
    RateLimitedError,
    ServerError,
    TempMailCheck,
    TempMailCheckError,
)

from conftest import VALID_KEY


def test_legit_is_allowed(client):
    decision = client.is_allowed("jane@gmail.com")

    assert isinstance(decision, Decision)
    assert decision.allowed is True
    assert decision.reason == "gmail.com accepts email and is not a disposable provider."
    assert decision.result is not None and decision.result.verdict == "legit"
    assert decision.error is None
    assert decision.checked is True


def test_risky_is_allowed(client):
    decision = client.is_allowed("abc@privaterelay.appleid.com")
    assert decision.allowed is True
    assert decision.result.verdict == "risky"


def test_disposable_is_blocked(client):
    decision = client.is_allowed("jane@mailinator.com")

    assert decision.allowed is False
    assert decision.reason == "mailinator.com is a disposable (temporary) email provider."
    assert decision.result.verdict == "disposable"
    assert decision.error is None
    assert decision.checked is True


def test_undeliverable_is_blocked(client):
    decision = client.is_allowed("jane@nomx.example")
    assert decision.allowed is False
    assert decision.result.verdict == "undeliverable"


def test_invalid_422_is_blocked(client):
    decision = client.is_allowed("jane@@example")
    assert decision.allowed is False
    assert decision.reason == "Not a valid email address format."
    assert decision.result.verdict == "invalid"


def test_blocked_without_reason_gets_a_default(client, api):
    api.enqueue(200, {"status": 200, "is_legit": False, "verdict": "disposable", "reason": ""})
    decision = client.is_allowed("jane@gmail.com")
    assert decision.allowed is False
    assert decision.reason == "Please use a permanent email address."


@pytest.mark.parametrize(
    "status, body, headers, error_type",
    [
        (401, {"status": 401, "error": "Invalid API key."}, None, InvalidKeyError),
        (402, {"status": 402, "error": "Monthly limit reached. Upgrade your plan."}, None, LimitReachedError),
        (429, {"status": 429, "error": "Rate limit exceeded.", "retry_after": 1.0}, {"Retry-After": "1"}, RateLimitedError),
        (500, {"status": 500, "error": "Internal server error."}, None, ServerError),
        (503, "<html>Service Unavailable</html>", None, ServerError),
        (400, {"status": 400, "error": "Missing required parameter: email"}, None, TempMailCheckError),
        (200, "not json", None, TempMailCheckError),
    ],
)
def test_api_errors_fail_open(client, api, status, body, headers, error_type):
    api.enqueue(status, body, headers)
    decision = client.is_allowed("jane@mailinator.com")

    assert decision.allowed is True
    assert decision.reason is None
    assert decision.result is None
    assert decision.checked is False
    assert type(decision.error) is error_type
    assert decision.error.status == status


def test_rate_limited_error_keeps_retry_after(client, api):
    api.enqueue(429, {"status": 429, "error": "Rate limit exceeded."}, {"Retry-After": "3"})
    decision = client.is_allowed("jane@mailinator.com")
    assert decision.allowed is True
    assert decision.error.retry_after == 3.0


def test_timeout_fails_open(api):
    client = TempMailCheck(api_key=VALID_KEY, base_url=api.url, timeout=0.2)
    api.enqueue(200, {"status": 200, "is_legit": False, "verdict": "disposable", "reason": "x"}, delay=1.5)
    decision = client.is_allowed("jane@mailinator.com")

    assert decision.allowed is True
    assert isinstance(decision.error, tempmailcheck.TimeoutError)


def test_network_error_fails_open(dead_url):
    decision = TempMailCheck(api_key=VALID_KEY, base_url=dead_url).is_allowed("jane@mailinator.com")

    assert decision.allowed is True
    assert type(decision.error) is NetworkError


def test_missing_key_fails_open(api):
    decision = TempMailCheck(base_url=api.url).is_allowed("jane@mailinator.com")

    assert decision.allowed is True
    assert isinstance(decision.error, InvalidKeyError)
    assert api.requests == []


def test_fail_open_logs_a_warning_without_the_address(client, api, caplog):
    api.enqueue(500, {"status": 500, "error": "Internal server error."})
    with caplog.at_level(logging.WARNING, logger="tempmailcheck"):
        client.is_allowed("secret.person@mailinator.com")

    assert "allowing the email" in caplog.text
    assert "secret.person" not in caplog.text


def test_module_level_is_allowed(api, monkeypatch):
    monkeypatch.setenv("TEMPMAILCHECK_API_KEY", VALID_KEY)
    assert tempmailcheck.is_allowed("jane@mailinator.com", base_url=api.url).allowed is False
    assert tempmailcheck.is_allowed("jane@gmail.com", base_url=api.url).allowed is True
    assert api.last.headers["x-api-key"] == VALID_KEY
