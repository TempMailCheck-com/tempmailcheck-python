import json
import time

import pytest

import tempmailcheck
from tempmailcheck import (
    Account,
    BulkJob,
    CheckResult,
    DomainResult,
    InvalidKeyError,
    LimitReachedError,
    NetworkError,
    RateLimitedError,
    ServerError,
    TempMailCheck,
    TempMailCheckError,
)

from conftest import COMPLETED_JOB, PROCESSING_JOB, VALID_KEY

# check()


def test_check_legit(client, api):
    result = client.check("Jane.Doe+news@gmail.com")

    assert isinstance(result, CheckResult)
    assert result.is_legit is True
    assert result.verdict == "legit"
    assert result.reason == "gmail.com accepts email and is not a disposable provider."
    assert result.email == "jane.doe+news@gmail.com"
    assert result.domain == "gmail.com"
    assert result.flags == ["free_provider"]
    assert result.free_provider is True
    assert result.privacy_relay is False
    assert result.score == 0.9
    assert result.credits_remaining == 950
    assert result.status == 200
    assert result.did_you_mean is None  # Pro field, absent on Free

    req = api.last
    assert req.method == "GET"
    assert req.path == "/v1/check"
    assert req.query == {"email": "Jane.Doe+news@gmail.com"}  # "+" survived URL encoding
    assert req.headers["x-api-key"] == VALID_KEY
    assert req.headers["accept"] == "application/json"
    assert req.headers["user-agent"].startswith("tempmailcheck-python/" + tempmailcheck.__version__)


def test_unknown_fields_are_kept(client):
    result = client.check("jane@gmail.com")

    assert result.extra == {"brand_new_field": {"added": "later"}}
    assert result.get("brand_new_field") == {"added": "later"}
    assert result.raw["brand_new_field"] == {"added": "later"}
    assert result.raw["is_legit"] is True
    assert result.get("missing", "default") == "default"


def test_check_disposable(client):
    result = client.check("jane@mailinator.com")

    assert result.is_legit is False
    assert result.verdict == "disposable"
    assert result.disposable is True
    assert result.flags == ["disposable_domain"]
    assert result.reason == "mailinator.com is a disposable (temporary) email provider."


def test_check_risky_privacy_relay(client):
    result = client.check("abc123@privaterelay.appleid.com")

    assert result.is_legit is True
    assert result.verdict == "risky"
    assert result.privacy_relay is True
    assert result.relay_service == "Apple Hide My Email"
    assert result.flags == ["privacy_relay"]


def test_check_undeliverable(client):
    result = client.check("jane@nomx.example")

    assert result.is_legit is False
    assert result.verdict == "undeliverable"
    assert result.has_mx is False


def test_check_invalid_422_is_a_result(client):
    result = client.check("jane@@example")

    assert result.status == 422
    assert result.is_legit is False
    assert result.verdict == "invalid"
    assert result.valid_syntax is False
    assert result.flags == ["invalid_syntax"]
    assert result.reason == "Not a valid email address format."
    assert result.error == "Invalid email format."


def test_check_422_without_verdict_is_reported_as_invalid(client):
    # The API's "Email address too long." 422 has no verdict fields.
    result = client.check("a" * 250 + "@example.com")

    assert result.is_legit is False
    assert result.verdict == "invalid"
    assert result.reason == "Email address too long."
    assert result.flags == ["invalid_syntax"]
    assert result.raw == {"status": 422, "error": "Email address too long."}  # untouched


def test_pro_fields_are_typed(client, api):
    api.enqueue(200, {
        "status": 200, "email": "jane@gmial.com", "domain": "gmial.com", "is_legit": True, "verdict": "risky",
        "reason": "Possible typo.", "flags": ["domain_typo", "random_address"], "did_you_mean": "jane@gmail.com",
        "normalized_email": "jane@gmial.com", "mx_records": [{"host": "mx.gmial.com", "priority": 10}],
        "mx_provider": None, "mx_provider_grade": "unknown", "role_account": False, "domain_age_days": 12,
        "random_address": True, "risk_score": 0.55, "risk_level": "medium",
    })
    result = client.check("jane@gmial.com")

    assert result.did_you_mean == "jane@gmail.com"
    assert result.mx_records == [{"host": "mx.gmial.com", "priority": 10}]
    assert result.domain_age_days == 12
    assert result.random_address is True
    assert result.risk_level == "medium"
    assert result.extra == {}


# Errors


def test_401_invalid_key(api):
    client = TempMailCheck(api_key="wrong-key", base_url=api.url)
    with pytest.raises(InvalidKeyError) as info:
        client.check("jane@gmail.com")

    assert info.value.status == 401
    assert info.value.message == "Invalid API key."
    assert info.value.body == {"status": 401, "error": "Invalid API key."}
    assert str(info.value) == "Invalid API key. (HTTP 401)"


def test_402_limit_reached(client, api):
    api.enqueue(402, {"status": 402, "error": "Daily limit reached. Upgrade your plan.",
                      "daily_limit": 100, "requests_today": 100})
    with pytest.raises(LimitReachedError) as info:
        client.check("jane@gmail.com")

    assert info.value.status == 402
    assert info.value.message == "Daily limit reached. Upgrade your plan."
    assert info.value.body["daily_limit"] == 100


def test_429_uses_retry_after_header(client, api):
    api.enqueue(429, {"status": 429, "error": "Rate limit exceeded.", "retry_after": 0.5}, {"Retry-After": "2"})
    with pytest.raises(RateLimitedError) as info:
        client.check("jane@gmail.com")

    assert info.value.status == 429
    assert info.value.retry_after == 2.0
    assert info.value.message == "Rate limit exceeded."


def test_429_falls_back_to_body_retry_after(client, api):
    api.enqueue(429, {"status": 429, "error": "Rate limit exceeded.", "retry_after": 0.5})
    with pytest.raises(RateLimitedError) as info:
        client.check("jane@gmail.com")
    assert info.value.retry_after == 0.5


def test_429_http_date_retry_after(client, api):
    future = time.strftime("%a, %d %b %Y %H:%M:%S GMT", time.gmtime(time.time() + 30))
    api.enqueue(429, {"status": 429, "error": "Rate limit exceeded."}, {"Retry-After": future})
    with pytest.raises(RateLimitedError) as info:
        client.check("jane@gmail.com")
    assert 25 <= info.value.retry_after <= 31


def test_429_without_retry_after(client, api):
    api.enqueue(429, {"status": 429, "error": "Rate limit exceeded."})
    with pytest.raises(RateLimitedError) as info:
        client.check("jane@gmail.com")
    assert info.value.retry_after is None


def test_500_server_error(client, api):
    api.enqueue(500, {"status": 500, "error": "Internal server error."})
    with pytest.raises(ServerError) as info:
        client.check("jane@gmail.com")
    assert info.value.status == 500
    assert info.value.message == "Internal server error."


def test_502_html_body(client, api):
    api.enqueue(502, "<html><body>Bad gateway</body></html>")
    with pytest.raises(ServerError) as info:
        client.check("jane@gmail.com")
    assert info.value.status == 502
    assert info.value.message == "Bad Gateway"
    assert info.value.body is None


def test_400_is_a_plain_error(client):
    with pytest.raises(TempMailCheckError) as info:
        client.check("")
    assert type(info.value) is TempMailCheckError
    assert info.value.status == 400
    assert info.value.message == "Missing required parameter: email"


def test_timeout(api):
    client = TempMailCheck(api_key=VALID_KEY, base_url=api.url, timeout=0.2)
    api.enqueue(200, {"status": 200, "is_legit": True, "verdict": "legit", "reason": "ok"}, delay=1.5)
    started = time.monotonic()
    with pytest.raises(tempmailcheck.TimeoutError) as info:
        client.check("jane@gmail.com")

    assert time.monotonic() - started < 1.2
    assert isinstance(info.value, NetworkError)  # TimeoutError is a NetworkError
    assert info.value.status is None
    assert "0.2 seconds" in str(info.value)


def test_network_error(dead_url):
    client = TempMailCheck(api_key=VALID_KEY, base_url=dead_url)
    with pytest.raises(NetworkError) as info:
        client.check("jane@gmail.com")

    assert not isinstance(info.value, tempmailcheck.TimeoutError)
    assert info.value.status is None


def test_non_json_success_is_an_error(client, api):
    api.enqueue(200, "<html>captive portal</html>")
    with pytest.raises(TempMailCheckError) as info:
        client.check("jane@gmail.com")
    assert info.value.status == 200


def test_missing_is_legit_is_an_error(client, api):
    api.enqueue(200, {"status": 200, "verdict": "legit", "reason": "ok"})
    with pytest.raises(TempMailCheckError, match="is_legit"):
        client.check("jane@gmail.com")


def test_non_boolean_is_legit_is_an_error(client, api):
    api.enqueue(200, {"status": 200, "is_legit": "false", "verdict": "disposable", "reason": "x"})
    with pytest.raises(TempMailCheckError, match="boolean"):
        client.check("jane@gmail.com")


def test_redirects_are_not_followed(client, api):
    api.enqueue(302, "", {"Location": "https://elsewhere.example/steal"})
    with pytest.raises(TempMailCheckError) as info:
        client.check("jane@gmail.com")

    assert info.value.status == 302
    assert "elsewhere.example" in info.value.message
    assert len(api.requests) == 1


def test_email_must_be_a_string(client):
    with pytest.raises(TypeError):
        client.check(None)


# API key


def test_key_from_environment(api, monkeypatch):
    monkeypatch.setenv("TEMPMAILCHECK_API_KEY", VALID_KEY)
    client = TempMailCheck(base_url=api.url)

    assert client.check("jane@gmail.com").is_legit is True
    assert api.last.headers["x-api-key"] == VALID_KEY


def test_explicit_key_beats_environment(api, monkeypatch):
    monkeypatch.setenv("TEMPMAILCHECK_API_KEY", "env-key")
    client = TempMailCheck(api_key=VALID_KEY, base_url=api.url)
    client.check("jane@gmail.com")
    assert api.last.headers["x-api-key"] == VALID_KEY


def test_missing_key_fails_without_a_request(api):
    client = TempMailCheck(base_url=api.url)
    with pytest.raises(InvalidKeyError, match="TEMPMAILCHECK_API_KEY"):
        client.check("jane@gmail.com")
    assert api.requests == []


@pytest.mark.parametrize("key", ["\u201ctest-key\u201d", "test\nkey", "test key"])
def test_unsendable_key_fails_without_a_request(api, key):
    client = TempMailCheck(api_key=key, base_url=api.url)
    with pytest.raises(InvalidKeyError, match="header"):
        client.check("jane@gmail.com")
    assert client.is_allowed("jane@mailinator.com").allowed is True  # still fails open
    assert api.requests == []


def test_repr_hides_key():
    client = TempMailCheck(api_key="secret-123")
    assert "secret-123" not in repr(client)
    assert "api_key=set" in repr(client)


def test_constructor_validation():
    assert TempMailCheck(api_key="k", base_url="https://example.com/v1/").base_url == "https://example.com/v1"
    assert TempMailCheck(api_key="k").timeout == 3.0
    with pytest.raises(ValueError):
        TempMailCheck(api_key="k", base_url="file:///etc/passwd")
    with pytest.raises(ValueError):
        TempMailCheck(api_key="k", base_url="https://")
    with pytest.raises(ValueError):
        TempMailCheck(api_key="k", timeout=0)


# check_domain()


def test_check_domain_legit(client, api):
    result = client.check_domain("example.com")

    assert isinstance(result, DomainResult)
    assert result.is_legit is True
    assert result.verdict == "legit"
    assert result.domain == "example.com"
    assert result.flags == []
    assert api.last.path == "/v1/domain"
    assert api.last.query == {"domain": "example.com"}


def test_check_domain_disposable(client):
    result = client.check_domain("mailinator.com")
    assert result.is_legit is False
    assert result.verdict == "disposable"
    assert result.disposable is True


def test_check_domain_invalid_422(client):
    result = client.check_domain("not a domain")

    assert result.status == 422
    assert result.is_legit is False
    assert result.verdict == "invalid"
    assert result.reason == "Invalid domain format."


# Bulk


def test_bulk(client, api):
    job = client.bulk(["jane@gmail.com", "test@mailinator.com", "info@company.com"])

    assert isinstance(job, BulkJob)
    assert job.job_id == COMPLETED_JOB
    assert job.job_status == "pending"
    assert job.total == 3
    assert job.estimated_seconds == 1
    assert job.poll_url == "/api/v1/bulk/" + COMPLETED_JOB
    assert job.done is False
    assert job.results == []

    req = api.last
    assert req.method == "POST"
    assert req.path == "/v1/bulk"
    assert req.headers["content-type"] == "application/json"
    assert json.loads(req.body) == {"emails": ["jane@gmail.com", "test@mailinator.com", "info@company.com"]}


def test_bulk_accepts_any_iterable(client, api):
    client.bulk(e for e in ("a@gmail.com", "b@gmail.com"))
    assert json.loads(api.last.body) == {"emails": ["a@gmail.com", "b@gmail.com"]}


def test_bulk_rejects_a_single_string(client, api):
    with pytest.raises(TypeError):
        client.bulk("jane@gmail.com")
    assert api.requests == []


def test_bulk_needs_a_paid_plan(client, api):
    api.enqueue(402, {"status": 402, "error": "Bulk endpoint requires Pro or Premium plan."})
    with pytest.raises(LimitReachedError, match="Pro or Premium"):
        client.bulk(["jane@gmail.com"])


def test_bulk_status_completed(client, api):
    job = client.bulk_status(COMPLETED_JOB)

    assert api.last.path == "/v1/bulk/" + COMPLETED_JOB
    assert job.job_status == "completed"
    assert job.done is True
    assert job.processed == 3
    assert [r.verdict for r in job.results] == ["legit", "disposable", "invalid"]
    assert all(isinstance(r, CheckResult) for r in job.results)
    assert job.results[1].is_legit is False
    assert job.results[2].disposable is None


def test_bulk_status_processing(client):
    job = client.bulk_status(PROCESSING_JOB)
    assert job.job_status == "processing"
    assert job.done is False
    assert job.processed == 150
    assert job.results == []


def test_bulk_status_not_found(client):
    with pytest.raises(TempMailCheckError) as info:
        client.bulk_status("bulk_" + "c" * 32)
    assert info.value.status == 404
    assert info.value.message == "Job not found."


def test_bulk_status_escapes_job_id(client, api):
    with pytest.raises(TempMailCheckError):
        client.bulk_status("../account")
    assert api.last.path == "/v1/bulk/..%2Faccount"


# account()


def test_account(client, api):
    account = client.account()

    assert isinstance(account, Account)
    assert account.plan == "free"
    assert account.credits_remaining == 50
    assert account.requests_today == 50
    assert account.daily_limit == 100
    assert account.monthly_limit == 1000
    assert account.rate_limit_per_second == 1
    assert api.last.path == "/v1/account"


# Models


def test_from_dict_round_trip():
    data = {"is_legit": False, "verdict": "disposable", "reason": "x", "flags": None, "future": 1}
    result = CheckResult.from_dict(data)
    assert result.flags == []
    assert result.extra == {"future": 1}
    assert CheckResult.from_dict(result.raw) == result


def test_from_dict_requires_core_fields():
    with pytest.raises(ValueError, match="verdict"):
        CheckResult.from_dict({"is_legit": True, "reason": "x"})
