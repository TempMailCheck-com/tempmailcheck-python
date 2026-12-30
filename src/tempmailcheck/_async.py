"""An asyncio client that runs the synchronous client in a worker thread.

No extra dependencies: each call is handed to the event loop's default
thread pool, so the loop keeps serving other requests while it waits.
"""

import asyncio
import functools
from typing import Any, Callable, Iterable, Optional, TypeVar

from ._client import DEFAULT_BASE_URL, DEFAULT_TIMEOUT, TempMailCheck
from ._models import Account, BulkJob, CheckResult, Decision, DomainResult

__all__ = ["AsyncTempMailCheck"]

_T = TypeVar("_T")


class AsyncTempMailCheck:
    """Async version of :class:`TempMailCheck`, with the same arguments and methods.

    Every method is a coroutine::

        tmc = AsyncTempMailCheck()
        decision = await tmc.is_allowed("jane@mailinator.com")
    """

    def __init__(
        self,
        api_key: Optional[str] = None,
        base_url: str = DEFAULT_BASE_URL,
        timeout: float = DEFAULT_TIMEOUT,
    ) -> None:
        self.sync = TempMailCheck(api_key=api_key, base_url=base_url, timeout=timeout)

    def __repr__(self) -> str:
        return "Async" + repr(self.sync)

    async def _run(self, func: Callable[..., _T], *args: Any) -> _T:
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(None, functools.partial(func, *args))

    async def check(self, email: str) -> CheckResult:
        return await self._run(self.sync.check, email)

    async def check_domain(self, domain: str) -> DomainResult:
        return await self._run(self.sync.check_domain, domain)

    async def bulk(self, emails: Iterable[str]) -> BulkJob:
        if isinstance(emails, (str, bytes)):
            raise TypeError("emails must be a list of addresses, not a single string")
        return await self._run(self.sync.bulk, list(emails))

    async def bulk_status(self, job_id: str) -> BulkJob:
        return await self._run(self.sync.bulk_status, job_id)

    async def account(self) -> Account:
        return await self._run(self.sync.account)

    async def is_allowed(self, email: str) -> Decision:
        return await self._run(self.sync.is_allowed, email)
