"""Thin Paystack REST client. Only the endpoints Who You Know uses.

Docs: https://paystack.com/docs/api/
"""

import hashlib
import hmac
import logging

import requests
from django.conf import settings

log = logging.getLogger("apps.payments")


class PaystackError(Exception):
    def __init__(self, message, response=None):
        super().__init__(message)
        self.response = response or {}


def _request(method, path, **kwargs):
    if not settings.PAYSTACK_SECRET_KEY:
        raise PaystackError("PAYSTACK_SECRET_KEY is not set")
    headers = {
        "Authorization": f"Bearer {settings.PAYSTACK_SECRET_KEY}",
        "Content-Type": "application/json",
    }
    try:
        r = requests.request(
            method, f"{settings.PAYSTACK_BASE_URL}{path}", headers=headers, timeout=20, **kwargs
        )
        body = r.json()
    except (requests.RequestException, ValueError) as exc:
        raise PaystackError(f"Paystack request failed: {exc}") from exc
    if not r.ok or not body.get("status"):
        log.warning("Paystack %s %s -> %s %s", method, path, r.status_code, body.get("message"))
        raise PaystackError(body.get("message", "Paystack error"), body)
    return body["data"]


# --- Accepting payments ----------------------------------------------------
def initialize_transaction(*, email, amount, reference, currency, callback_url, metadata=None):
    return _request(
        "POST",
        "/transaction/initialize",
        json={
            "email": email,
            "amount": amount,
            "reference": reference,
            "currency": currency,
            "callback_url": callback_url,
            "metadata": metadata or {},
        },
    )


def verify_transaction(reference):
    return _request("GET", f"/transaction/verify/{reference}")


# --- Payouts ---------------------------------------------------------------
def list_banks(currency, kind=None):
    params = {"currency": currency, "perPage": 100}
    if kind:
        params["type"] = kind
    return _request("GET", "/bank", params=params)


def resolve_account(account_number, bank_code):
    return _request(
        "GET", "/bank/resolve", params={"account_number": account_number, "bank_code": bank_code}
    )


def create_recipient(*, kind, name, account_number, bank_code, currency):
    return _request(
        "POST",
        "/transferrecipient",
        json={
            "type": kind,
            "name": name,
            "account_number": account_number,
            "bank_code": bank_code,
            "currency": currency,
        },
    )


def initiate_transfer(*, amount, recipient_code, reference, reason, currency):
    # `reference` makes the call idempotent: retrying with the same reference
    # will not send money twice.
    return _request(
        "POST",
        "/transfer",
        json={
            "source": "balance",
            "amount": amount,
            "recipient": recipient_code,
            "reference": reference,
            "reason": reason,
            "currency": currency,
        },
    )


def verify_transfer(reference):
    return _request("GET", f"/transfer/verify/{reference}")


def create_refund(*, transaction_reference, amount=None):
    payload = {"transaction": transaction_reference}
    if amount:
        payload["amount"] = amount
    return _request("POST", "/refund", json=payload)


def fetch_refund(refund_id):
    return _request("GET", f"/refund/{refund_id}")


def list_refunds(*, from_date, to_date, page=1, per_page=100):
    return _request(
        "GET",
        "/refund",
        params={
            "from": from_date,
            "to": to_date,
            "page": page,
            "perPage": per_page,
        },
    )


def fetch_balance():
    return _request("GET", "/balance")


# --- Webhooks --------------------------------------------------------------
def valid_signature(raw_body: bytes, signature: str) -> bool:
    """Paystack signs the raw body with HMAC-SHA512 using your secret key."""
    if not signature or not settings.PAYSTACK_SECRET_KEY:
        return False
    expected = hmac.new(settings.PAYSTACK_SECRET_KEY.encode(), raw_body, hashlib.sha512).hexdigest()
    return hmac.compare_digest(expected, signature)
