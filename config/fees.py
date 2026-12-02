from django.core.exceptions import ImproperlyConfigured

SUPPORTED_CURRENCIES = {"GHS", "NGN"}


def parse_client_fee_schedule(value):
    schedule = {}
    if not value.strip():
        return schedule

    for item in value.split(";"):
        parts = item.strip().split(":")
        if len(parts) != 4:
            raise ImproperlyConfigured(
                "CLIENT_FEE_SCHEDULE entries must be CURRENCY:RATE_BPS:FIXED_MINOR:CAP_MINOR."
            )
        currency, rate_text, fixed_text, cap_text = parts
        currency = currency.upper()
        if currency not in SUPPORTED_CURRENCIES or currency in schedule:
            raise ImproperlyConfigured(
                "CLIENT_FEE_SCHEDULE must contain one entry per supported currency."
            )
        try:
            rate_bps, fixed_minor, cap_minor = map(
                int, (rate_text, fixed_text, cap_text)
            )
        except ValueError as exc:
            raise ImproperlyConfigured("CLIENT_FEE_SCHEDULE values must be integers.") from exc
        if not 0 <= rate_bps < 10_000 or fixed_minor < 0 or cap_minor < 0:
            raise ImproperlyConfigured("CLIENT_FEE_SCHEDULE contains invalid fee values.")
        if rate_bps == 0 and fixed_minor == 0:
            raise ImproperlyConfigured("Each fee schedule entry must charge a positive fee.")
        schedule[currency] = (rate_bps, fixed_minor, cap_minor)

    return schedule
