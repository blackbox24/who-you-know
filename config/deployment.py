from django.core.exceptions import ImproperlyConfigured


def validate_deployment_settings(
    *,
    debug,
    secret_key,
    database_url,
    allowed_hosts,
    site_url,
    payout_mode,
    paystack_secret_key,
    email_backend,
    email_host,
    default_from_email,
    operations_email,
    client_fee_schedule,
    who_you_know_currency,
):
    errors = []
    if payout_mode not in {"simulated", "paystack"}:
        errors.append("PAYOUT_MODE must be explicitly set to 'paystack' or 'simulated'.")
    elif payout_mode == "simulated":
        if not debug:
            errors.append("PAYOUT_MODE=simulated is not allowed when DJANGO_DEBUG=False.")
        if paystack_secret_key.startswith("sk_live_"):
            errors.append("Simulated payouts/refunds cannot be used with a live Paystack key.")
    elif not paystack_secret_key:
        errors.append("PAYSTACK_SECRET_KEY is required when PAYOUT_MODE=paystack.")

    if not debug:
        if not secret_key:
            errors.append("DJANGO_SECRET_KEY is required when DJANGO_DEBUG=False.")
        if not database_url.startswith(("postgres://", "postgresql://")):
            errors.append("A PostgreSQL DATABASE_URL is required when DJANGO_DEBUG=False.")
        if not allowed_hosts or "*" in allowed_hosts:
            errors.append("Set DJANGO_ALLOWED_HOSTS explicitly without a wildcard.")
        if not site_url.startswith("https://"):
            errors.append("SITE_URL must use https:// when DJANGO_DEBUG=False.")
        if payout_mode != "paystack":
            errors.append("PAYOUT_MODE=paystack is required when DJANGO_DEBUG=False.")
        if not {"GHS", "NGN"}.issubset(client_fee_schedule):
            errors.append("CLIENT_FEE_SCHEDULE must configure both GHS and NGN in production.")
        if who_you_know_currency not in {"GHS", "NGN"}:
            errors.append("WHO_YOU_KNOW_CURRENCY must be GHS or NGN in production.")
        if email_backend == "django.core.mail.backends.console.EmailBackend" or not email_host:
            errors.append("Configure an SMTP EMAIL_BACKEND and EMAIL_HOST for production.")
        if not default_from_email or ".local" in default_from_email:
            errors.append("Set DEFAULT_FROM_EMAIL to a real sender address in production.")
        if "@" not in operations_email:
            errors.append("Set OPS_EMAIL to receive production operations alerts.")

    if errors:
        raise ImproperlyConfigured(" ".join(errors))
