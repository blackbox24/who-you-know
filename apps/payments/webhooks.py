"""Paystack webhook endpoint.

1. Reject anything without a valid HMAC-SHA512 signature.
2. Store the event once (dedupe_key is unique) — Paystack retries on non-200.
3. Dispatch to the money services, which are idempotent themselves.
4. Always answer 200 quickly once the event is stored.
"""

import json
import logging

from django.db import IntegrityError, transaction
from django.http import HttpResponse, HttpResponseBadRequest, HttpResponseForbidden
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from . import paystack, services
from .models import Transaction, WebhookEvent

log = logging.getLogger("apps.payments")


def _dedupe_key(event, data):
    ident = data.get("id") or data.get("reference") or data.get("transfer_code") or ""
    return f"{event}:{ident}:{data.get('status', '')}"


def handle_event(event, data):
    ref = data.get("reference", "")
    if event == "charge.success":
        if ref.startswith("VPF_"):
            services.confirm_funding(ref, data)
    elif event == "charge.failed":
        if ref.startswith("VPF_"):
            services.confirm_funding(ref, {**data, "status": "failed"})
    elif event == "transfer.success":
        services.complete_payout(ref, data)
    elif event == "transfer.failed":
        services.fail_payout(ref, data)
    elif event == "transfer.reversed":
        services.fail_payout(ref, data, reversed_=True)
    elif event == "refund.processed":
        txn = Transaction.objects.filter(
            kind=Transaction.Kind.REFUND, paystack_id=str(data.get("id", ""))
        ).first()
        if txn:
            services.complete_refund(txn.reference, data)
    elif event == "refund.failed":
        txn = Transaction.objects.filter(
            kind=Transaction.Kind.REFUND, paystack_id=str(data.get("id", ""))
        ).first()
        if txn:
            services.fail_refund(txn.reference, data)


@csrf_exempt
@require_POST
def paystack_webhook(request):
    if not paystack.valid_signature(request.body, request.headers.get("x-paystack-signature", "")):
        return HttpResponseForbidden("bad signature")
    try:
        payload = json.loads(request.body)
        event, data = payload["event"], payload.get("data", {})
    except (ValueError, KeyError):
        return HttpResponseBadRequest("bad payload")

    try:
        with transaction.atomic():
            record = WebhookEvent.objects.create(
                event=event, dedupe_key=_dedupe_key(event, data), payload=payload
            )
    except IntegrityError:
        return HttpResponse("duplicate")  # already handled

    try:
        handle_event(event, data)
        record.processed_at = timezone.now()
        record.save(update_fields=["processed_at"])
    except Exception as exc:  # keep the event; investigate from admin
        log.exception("Webhook %s failed", record.dedupe_key)
        record.error = repr(exc)
        record.save(update_fields=["error"])
    return HttpResponse("ok")
