"""Paystack webhook endpoint.

1. Reject anything without a valid HMAC-SHA512 signature.
2. Store the event once (dedupe_key is unique) — Paystack retries on non-200.
3. Dispatch to the money services, which are idempotent themselves.
4. Acknowledge only processed or already-processed events; failed processing remains retryable.
"""

import json
import logging
from datetime import timedelta

from django.db import transaction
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


def process_webhook_event(event_id):
    with transaction.atomic():
        record = WebhookEvent.objects.select_for_update().get(pk=event_id)
        if record.processed_at:
            return True

        record.attempts += 1
        try:
            with transaction.atomic():
                handle_event(record.event, record.payload.get("data", {}))
        except Exception as exc:
            delay_seconds = min(60 * 2 ** (record.attempts - 1), 3600)
            record.error = repr(exc)
            record.next_attempt_at = timezone.now() + timedelta(seconds=delay_seconds)
            record.save(update_fields=["attempts", "error", "next_attempt_at"])
            log.exception("Webhook %s processing failed", record.dedupe_key)
            return False

        record.processed_at = timezone.now()
        record.error = ""
        record.next_attempt_at = None
        record.save(update_fields=["attempts", "processed_at", "error", "next_attempt_at"])
    return True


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

    record, _ = WebhookEvent.objects.get_or_create(
        dedupe_key=_dedupe_key(event, data),
        defaults={"event": event, "payload": payload},
    )
    if not process_webhook_event(record.pk):
        return HttpResponse(status=503)
    return HttpResponse("ok")
