import pytest
from django.core.exceptions import ImproperlyConfigured

from config.deployment import validate_deployment_settings
from config.fees import parse_client_fee_schedule


def production_settings(**overrides):
    settings = {
        "debug": False,
        "secret_key": "production-secret",
        "database_url": "postgresql://db",
        "allowed_hosts": ["who-you-know.example"],
        "site_url": "https://who-you-know.example",
        "payout_mode": "paystack",
        "paystack_secret_key": "sk_live_secret",
        "email_backend": "django.core.mail.backends.smtp.EmailBackend",
        "email_host": "smtp.example",
        "default_from_email": "Who You Know <payments@example.com>",
        "operations_email": "ops@example.com",
        "client_fee_schedule": {"GHS": (195, 0, 10000), "NGN": (150, 0, 100000)},
        "who_you_know_currency": "GHS",
    }
    settings.update(overrides)
    return settings


def test_local_simulated_mode_accepts_test_keys():
    validate_deployment_settings(
        **production_settings(
            debug=True,
            payout_mode="simulated",
            paystack_secret_key="sk_test_secret",
            database_url="",
            allowed_hosts=["localhost"],
            site_url="http://localhost:8000",
            email_backend="django.core.mail.backends.console.EmailBackend",
            email_host="",
            default_from_email="Who You Know <no-reply@who-you-know.local>",
            operations_email="",
            client_fee_schedule={},
        )
    )


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"payout_mode": ""}, "PAYOUT_MODE must be explicitly set"),
        ({"payout_mode": "simulated"}, "PAYOUT_MODE=simulated is not allowed"),
        (
            {"payout_mode": "unknown"},
            "PAYOUT_MODE must be explicitly set",
        ),
        ({"paystack_secret_key": ""}, "PAYSTACK_SECRET_KEY is required"),
        ({"secret_key": ""}, "DJANGO_SECRET_KEY is required"),
        ({"database_url": "sqlite:///db.sqlite3"}, "PostgreSQL DATABASE_URL is required"),
        ({"allowed_hosts": []}, "DJANGO_ALLOWED_HOSTS explicitly"),
        ({"site_url": "http://who-you-know.example"}, "SITE_URL must use https://"),
        (
            {"email_backend": "django.core.mail.backends.console.EmailBackend"},
            "Configure an SMTP EMAIL_BACKEND",
        ),
        ({"email_host": ""}, "Configure an SMTP EMAIL_BACKEND"),
        (
            {"default_from_email": "Who You Know <no-reply@who-you-know.local>"},
            "DEFAULT_FROM_EMAIL",
        ),
        ({"operations_email": ""}, "OPS_EMAIL"),
        ({"client_fee_schedule": {}}, "CLIENT_FEE_SCHEDULE"),
        (
            {"who_you_know_currency": "USD"},
            "WHO_YOU_KNOW_CURRENCY must be GHS or NGN",
        ),
    ],
)
def test_production_rejects_missing_or_unsafe_settings(overrides, message):
    with pytest.raises(ImproperlyConfigured, match=message):
        validate_deployment_settings(**production_settings(**overrides))


def test_simulated_mode_rejects_live_paystack_key_even_in_debug():
    with pytest.raises(ImproperlyConfigured, match="cannot be used with a live Paystack key"):
        validate_deployment_settings(
            **production_settings(
                debug=True,
                payout_mode="simulated",
                database_url="",
                allowed_hosts=["localhost"],
                site_url="http://localhost:8000",
                email_backend="django.core.mail.backends.console.EmailBackend",
                email_host="",
                default_from_email="Who You Know <no-reply@who-you-know.local>",
                operations_email="",
            )
        )


def test_complete_production_settings_are_accepted():
    validate_deployment_settings(**production_settings())


def test_fee_schedule_parses_currency_rate_fixed_fee_and_cap():
    schedule = parse_client_fee_schedule("GHS:195:0:10000;NGN:150:50:0")
    assert schedule == {"GHS": (195, 0, 10000), "NGN": (150, 50, 0)}


@pytest.mark.parametrize(
    "schedule",
    ["GHS:invalid:0:0", "GHS:10000:0:0", "GHS:0:0:0", "GHS:10:0:0;GHS:20:0:0"],
)
def test_invalid_fee_schedule_is_rejected(schedule):
    with pytest.raises(ImproperlyConfigured):
        parse_client_fee_schedule(schedule)
