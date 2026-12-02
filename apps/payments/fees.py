from django.conf import settings
from django.core.exceptions import ImproperlyConfigured


def calculate_client_surcharge(principal_amount, currency):
    rule = settings.CLIENT_FEE_SCHEDULE.get(currency)
    if rule is None:
        if settings.DEBUG:
            return 0
        raise ImproperlyConfigured(f"No client fee schedule is configured for {currency}.")

    rate_bps, fixed_minor, cap_minor = rule
    rate_base = 10_000
    denominator = rate_base - rate_bps
    numerator = principal_amount * rate_bps + fixed_minor * rate_base
    fee = (numerator + denominator - 1) // denominator
    return min(fee, cap_minor) if cap_minor else fee
