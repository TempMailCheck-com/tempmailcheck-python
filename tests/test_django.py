"""The Django validator, against a minimal configured-settings Django."""

import pytest

django = pytest.importorskip("django")

from django.conf import settings  # noqa: E402

if not settings.configured:
    settings.configure(
        SECRET_KEY="tempmailcheck-tests",
        INSTALLED_APPS=[],
        CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache", "LOCATION": "tmc-tests"}},
        USE_TZ=True,
    )
    django.setup()

from django import forms  # noqa: E402
from django.core.cache import caches  # noqa: E402
from django.core.exceptions import ValidationError  # noqa: E402
from django.db import models  # noqa: E402
from django.test import override_settings  # noqa: E402

from tempmailcheck.django import validate_not_disposable  # noqa: E402

from conftest import VALID_KEY  # noqa: E402


class SignupForm(forms.Form):
    email = forms.EmailField(validators=[validate_not_disposable])


class Subscriber(models.Model):
    email = models.EmailField(validators=[validate_not_disposable])

    class Meta:
        app_label = "tempmailcheck_tests"


@pytest.fixture(autouse=True)
def tmc_settings(api):
    caches["default"].clear()
    with override_settings(TEMPMAILCHECK_API_KEY=VALID_KEY, TEMPMAILCHECK_BASE_URL=api.url):
        yield
    caches["default"].clear()


def test_disposable_raises_with_api_reason():
    with pytest.raises(ValidationError) as info:
        validate_not_disposable("jane@mailinator.com")

    assert info.value.messages == ["mailinator.com is a disposable (temporary) email provider."]
    assert info.value.code == "disposable_email"


def test_invalid_422_raises():
    with pytest.raises(ValidationError, match="Not a valid email address format"):
        validate_not_disposable("jane@@example")


def test_legit_and_risky_pass(api):
    validate_not_disposable("jane@gmail.com")
    validate_not_disposable("abc@privaterelay.appleid.com")
    assert len(api.requests) == 2


def test_empty_value_makes_no_request(api):
    validate_not_disposable("")
    validate_not_disposable(None)
    assert api.requests == []


@pytest.mark.parametrize("status", [401, 402, 429, 500])
def test_api_errors_fail_open_and_are_not_cached(api, status):
    api.enqueue(status, {"status": status, "error": "nope"})
    validate_not_disposable("jane@mailinator.com")  # no exception: allowed

    with pytest.raises(ValidationError):  # next call asks the API again
        validate_not_disposable("jane@mailinator.com")
    assert len(api.requests) == 2


def test_timeout_fails_open(api):
    api.enqueue(200, {"status": 200, "is_legit": False, "verdict": "disposable", "reason": "x"}, delay=1.5)
    with override_settings(TEMPMAILCHECK_TIMEOUT=0.2):
        validate_not_disposable("jane@mailinator.com")


def test_answers_are_cached_per_address(api):
    for _ in range(3):
        with pytest.raises(ValidationError):
            validate_not_disposable("jane@mailinator.com")
    with pytest.raises(ValidationError):
        validate_not_disposable("  JANE@Mailinator.com ")  # same address
    validate_not_disposable("jane@gmail.com")
    validate_not_disposable("jane@gmail.com")

    assert [r.query["email"] for r in api.requests] == ["jane@mailinator.com", "jane@gmail.com"]


def test_cache_can_be_turned_off(api):
    with override_settings(TEMPMAILCHECK_CACHE=None):
        validate_not_disposable("jane@gmail.com")
        validate_not_disposable("jane@gmail.com")
    assert len(api.requests) == 2


def test_broken_cache_alias_still_validates(api):
    with override_settings(TEMPMAILCHECK_CACHE="no-such-cache"):
        with pytest.raises(ValidationError):
            validate_not_disposable("jane@mailinator.com")


def test_key_falls_back_to_environment(api, monkeypatch):
    monkeypatch.setenv("TEMPMAILCHECK_API_KEY", VALID_KEY)
    with override_settings(TEMPMAILCHECK_API_KEY=None):
        with pytest.raises(ValidationError):
            validate_not_disposable("jane@mailinator.com")
    assert api.last.headers["x-api-key"] == VALID_KEY


def test_missing_key_fails_open(api):
    with override_settings(TEMPMAILCHECK_API_KEY=None):
        validate_not_disposable("jane@mailinator.com")
    assert api.requests == []


def test_form_field():
    form = SignupForm(data={"email": "jane@mailinator.com"})
    assert not form.is_valid()
    assert form.errors["email"] == ["mailinator.com is a disposable (temporary) email provider."]

    assert SignupForm(data={"email": "jane@gmail.com"}).is_valid()


def test_model_field():
    with pytest.raises(ValidationError) as info:
        Subscriber(email="jane@mailinator.com").clean_fields()
    assert info.value.message_dict == {"email": ["mailinator.com is a disposable (temporary) email provider."]}

    Subscriber(email="jane@gmail.com").clean_fields()


def test_drf_serializer_field():
    serializers = pytest.importorskip("rest_framework.serializers")

    class SignupSerializer(serializers.Serializer):
        email = serializers.EmailField(validators=[validate_not_disposable])

    bad = SignupSerializer(data={"email": "jane@mailinator.com"})
    assert not bad.is_valid()
    assert [str(e) for e in bad.errors["email"]] == ["mailinator.com is a disposable (temporary) email provider."]
    assert bad.errors["email"][0].code == "disposable_email"

    assert SignupSerializer(data={"email": "jane@gmail.com"}).is_valid()
