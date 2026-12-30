# TempMailCheck for Python

The official Python client for [TempMailCheck](https://tempmailcheck.com). It tells you whether an email
address is legit, disposable or undeliverable, and why, so you can stop throwaway signups.

- No dependencies: built on the standard library's `urllib`.
- Python 3.8 and later, fully typed (`py.typed`).
- A fail-open helper, so a slow network never blocks a real user.
- A Django validator for forms, models and Django REST framework.

Full API reference: <https://tempmailcheck.com/docs>

## Install

```bash
pip install tempmailcheck
```

Get a free API key: [sign in with your email](https://tempmailcheck.com/dashboard/login), then copy the key
from **Dashboard → API Key**. Store it in the `TEMPMAILCHECK_API_KEY` environment variable and use it on your
server only. Never put it in browser or mobile app code.

## Quick start

```python
from tempmailcheck import TempMailCheck

tmc = TempMailCheck()  # reads TEMPMAILCHECK_API_KEY, or pass api_key="..."

result = tmc.check("jane@mailinator.com")
result.is_legit  # False
result.verdict   # "disposable"
result.reason    # "mailinator.com is a disposable (temporary) email provider."
result.flags     # ["disposable_domain"]
```

`TempMailCheck(api_key=None, base_url="https://api.tempmailcheck.com/v1", timeout=3.0)`. The timeout, in
seconds, applies to connecting and to each read. One client can be shared across threads.

### Results

Results are dataclasses: `CheckResult`, `DomainResult`, `BulkJob` and `Account`. Fields from the
[docs](https://tempmailcheck.com/docs#check) are attributes. Fields that need a higher plan (for example
`did_you_mean`, `role_account`, `random_address` on Pro, `risk_level` on Premium) are `None` on lower plans.

Nothing the API sends is lost:

- `result.raw` is the full JSON body.
- `result.extra` holds fields added to the API after this release.
- `result.get("field")` reads either kind.

An invalid address is a normal result, not an exception: HTTP 422 with `verdict == "invalid"` and
`is_legit == False`.

### Other endpoints

```python
tmc.check_domain("example.com")  # DomainResult, same verdicts as check()

account = tmc.account()          # doesn't use a check
account.plan, account.credits_remaining

# Bulk checks (Pro and Premium). Jobs are picked up within about a minute.
import time

job = tmc.bulk(["jane@gmail.com", "test@mailinator.com", "info@company.com"])
while not job.done:              # done: "completed" or "failed"
    time.sleep(10)
    job = tmc.bulk_status(job.job_id)

for r in job.results:            # list of CheckResult
    print(r.email, r.verdict, r.reason)
```

### Async

`AsyncTempMailCheck` has the same arguments and methods as coroutines. It runs the client in a worker thread,
so it needs no extra dependencies.

```python
from tempmailcheck import AsyncTempMailCheck

tmc = AsyncTempMailCheck()
decision = await tmc.is_allowed("jane@mailinator.com")
```

## The fail-open helper

`is_allowed()` turns a check into a yes/no decision for a signup form:

```python
decision = tmc.is_allowed(email)
if not decision.allowed:
    raise ValueError(decision.reason)  # safe to show to the user
```

It blocks only when the API answers `is_legit: false` (invalid, disposable or undeliverable). If the check
fails (timeout, network error, 401, 402, 429, 5xx or an unexpected response), it lets the address through
and logs a warning on the `tempmailcheck` logger. The address itself is never logged. An outage, an exhausted
quota or a slow network never blocks a real user.

| `Decision` field | Meaning |
| --- | --- |
| `allowed` | `False` only when the API said `is_legit: false`. |
| `reason` | The API's reason. `None` when the check failed. |
| `result` | The full `CheckResult`, or `None` when the check failed. |
| `error` | The exception that made it fail open, or `None`. |
| `checked` | `True` when the answer came from the API. Cache only these. |

There's also a one-off shortcut: `tempmailcheck.is_allowed(email)`.

## Django

```bash
pip install "tempmailcheck[django]"
```

Set your key in `settings.py`, or leave it in the `TEMPMAILCHECK_API_KEY` environment variable:

```python
TEMPMAILCHECK_API_KEY = os.environ["TEMPMAILCHECK_API_KEY"]
```

`validate_not_disposable` raises `ValidationError` with the API's reason (code `"disposable_email"`). It fails
open like `is_allowed()`, and caches real answers per address for 10 minutes in your Django cache.

**Form**

```python
from django import forms
from tempmailcheck.django import validate_not_disposable

class SignupForm(forms.Form):
    email = forms.EmailField(max_length=254, validators=[validate_not_disposable])
```

`form.is_valid()` is `False` for a disposable address, and `form.errors["email"]` holds the reason.

**Model**

```python
from django.db import models
from tempmailcheck.django import validate_not_disposable

class Subscriber(models.Model):
    email = models.EmailField(unique=True, validators=[validate_not_disposable])
```

Model validators run in `full_clean()`, model forms and the admin, not on `save()`. Each validation can call
the API (cached for 10 minutes), including admin edits. If you only want to check at signup, put the validator
on the signup form instead.

**Django REST framework**

```python
from rest_framework import serializers
from tempmailcheck.django import validate_not_disposable

class SignupSerializer(serializers.Serializer):
    email = serializers.EmailField(validators=[validate_not_disposable])
```

A `ModelSerializer` picks up the validator from the model field automatically.

**Settings** (all optional)

| Setting | Default | Meaning |
| --- | --- | --- |
| `TEMPMAILCHECK_API_KEY` | env var | Your API key. |
| `TEMPMAILCHECK_TIMEOUT` | `3` | Seconds to wait for the API. |
| `TEMPMAILCHECK_CACHE` | `"default"` | Cache alias for answers. `None` turns caching off. |
| `TEMPMAILCHECK_CACHE_TIMEOUT` | `600` | Seconds to keep an answer. |
| `TEMPMAILCHECK_BASE_URL` | API URL | For tests or a proxy. |

Importing `tempmailcheck` never imports Django. Only `tempmailcheck.django` does.

## Flask

```python
from flask import Flask, jsonify, request
from tempmailcheck import TempMailCheck

app = Flask(__name__)
tmc = TempMailCheck()


@app.post("/signup")
def signup():
    payload = request.get_json(silent=True)
    email = payload.get("email") if isinstance(payload, dict) else None
    email = email.strip() if isinstance(email, str) else ""
    if not email:
        return jsonify(error="Email is required."), 400

    decision = tmc.is_allowed(email)
    if not decision.allowed:
        return jsonify(error=decision.reason), 422

    # Create the user here.
    suggestion = decision.result.did_you_mean if decision.result else None  # Pro: typo fix
    return jsonify(ok=True, suggestion=suggestion), 201
```

## FastAPI

**As a dependency** (recommended). The async client keeps the event loop free while it waits:

```python
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException
from pydantic import BaseModel
from tempmailcheck import AsyncTempMailCheck

app = FastAPI()
tmc = AsyncTempMailCheck()


class Signup(BaseModel):
    email: str
    password: str


async def permanent_email(body: Signup) -> Signup:
    decision = await tmc.is_allowed(body.email)
    if not decision.allowed:
        raise HTTPException(status_code=422, detail=decision.reason)
    return body


@app.post("/signup", status_code=201)
async def signup(body: Annotated[Signup, Depends(permanent_email)]):
    # Create the user here.
    return {"ok": True}
```

**As a Pydantic validator.** Simpler, and it works wherever the model is used. Pydantic validators are
synchronous, though, and FastAPI runs them on the event loop, so a slow answer (up to the timeout) holds up
other requests. Prefer the dependency for busy apps.

```python
from pydantic import BaseModel, field_validator
from tempmailcheck import TempMailCheck

tmc = TempMailCheck()


class Signup(BaseModel):
    email: str

    @field_validator("email")
    @classmethod
    def not_disposable(cls, email: str) -> str:
        decision = tmc.is_allowed(email)
        if not decision.allowed:
            raise ValueError(decision.reason)
        return email
```

FastAPI answers 422, and Pydantic puts "Value error, " in front of the reason.

## Errors

All exceptions derive from `TempMailCheckError` and carry `.message`, `.status` (the HTTP status, or `None` if
no response arrived) and `.body` (the parsed JSON error, if any).

| Exception | When | `is_allowed()` |
| --- | --- | --- |
| `InvalidKeyError` | 401: missing or invalid key, or no key configured | allows |
| `LimitReachedError` | 402: daily or monthly limit reached, not enough credits for a bulk batch, or the endpoint needs a higher plan | allows |
| `RateLimitedError` | 429: too many requests per second. `.retry_after` is the wait in seconds. | allows |
| `ServerError` | 5xx | allows |
| `NetworkError` | No response: DNS failure, refused connection, TLS error | allows |
| `TimeoutError` | No response within `timeout`. A subclass of `NetworkError`. | allows |
| `TempMailCheckError` | Anything else: 400, 404 (unknown bulk job), an unexpected response | allows |

A 422 is not an error: it comes back as a result with `verdict == "invalid"`.

`tempmailcheck.TimeoutError` has the same name as Python's built-in, so import the module rather than the
name:

```python
import time
import tempmailcheck

try:
    result = tmc.check(email)
except tempmailcheck.RateLimitedError as exc:
    time.sleep(exc.retry_after or 1)
except tempmailcheck.TimeoutError:
    ...
```

The client doesn't retry or follow redirects on its own. That keeps signups fast and the key on our host.

## What to block vs allow

| `verdict` | `is_legit` | Suggested action |
| --- | --- | --- |
| `invalid` | `false` | Block and show `reason`. |
| `disposable` | `false` | Block and show `reason`. |
| `undeliverable` | `false` | Block and show `reason`. |
| `risky` | `true` | Allow. Optionally ask the user to confirm, or offer `did_you_mean` (Pro). Privacy relays (`privacy_relay`) reach real inboxes. |
| `legit` | `true` | Allow. |
| API error | | Allow (fail open). Check again later if you need to. |

- **Block on `is_legit`, show `reason`.** It's written for end users.
- **Check once, at signup.** Store the result rather than re-checking the same address.
- **Server side only.** Never ship your key to the browser.

The verdict and flag lists are in the [docs](https://tempmailcheck.com/docs#verdicts).

## Development

```bash
python -m venv .venv && . .venv/bin/activate
pip install -e . pytest django djangorestframework
pytest
```

The tests run against a local mock server, so they need no API key or network access.

## Support

Questions, or a domain we got wrong? Email [support@tempmailcheck.com](mailto:support@tempmailcheck.com) or
open an issue at <https://github.com/TempMailCheck-com/tempmailcheck-python/issues>.

## License

MIT. See [LICENSE](LICENSE).
