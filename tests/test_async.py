import asyncio

import pytest

import tempmailcheck
from tempmailcheck import AsyncTempMailCheck, InvalidKeyError

from conftest import COMPLETED_JOB, VALID_KEY


def run(coro):
    return asyncio.run(coro)


def test_async_methods(api):
    tmc = AsyncTempMailCheck(api_key=VALID_KEY, base_url=api.url)

    async def main():
        return await asyncio.gather(
            tmc.check("jane@gmail.com"),
            tmc.check_domain("mailinator.com"),
            tmc.bulk(["jane@gmail.com"]),
            tmc.bulk_status(COMPLETED_JOB),
            tmc.account(),
        )

    check, domain, job, status, account = run(main())
    assert check.verdict == "legit"
    assert domain.verdict == "disposable"
    assert job.job_status == "pending"
    assert status.done is True
    assert account.plan == "free"


def test_async_is_allowed(api):
    tmc = AsyncTempMailCheck(api_key=VALID_KEY, base_url=api.url)
    assert run(tmc.is_allowed("jane@mailinator.com")).allowed is False
    assert run(tmc.is_allowed("jane@gmail.com")).allowed is True


def test_async_errors_propagate(api):
    tmc = AsyncTempMailCheck(api_key="wrong", base_url=api.url)
    with pytest.raises(InvalidKeyError):
        run(tmc.check("jane@gmail.com"))


def test_async_timeout_fails_open(api):
    tmc = AsyncTempMailCheck(api_key=VALID_KEY, base_url=api.url, timeout=0.2)
    api.enqueue(200, {"status": 200, "is_legit": False, "verdict": "disposable", "reason": "x"}, delay=1.5)
    decision = run(tmc.is_allowed("jane@mailinator.com"))
    assert decision.allowed is True
    assert isinstance(decision.error, tempmailcheck.TimeoutError)


def test_async_bulk_rejects_a_single_string(api):
    tmc = AsyncTempMailCheck(api_key=VALID_KEY, base_url=api.url)
    with pytest.raises(TypeError):
        run(tmc.bulk("jane@gmail.com"))
