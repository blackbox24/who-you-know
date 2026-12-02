"""Money flows: fund -> hold in escrow -> release (transfer) or refund.

Rules:
* Money state only changes on a *confirmed* signal from Paystack (verify call
  or signed webhook), never on a redirect alone.
* Every confirmation is idempotent: the Transaction row is locked and checked
  before anything is written, so a webhook and a callback racing each other
  (or Paystack retrying) can't double-credit escrow.
"""

import logging
from datetime import timedelta

from django.conf import settings
from django.db import IntegrityError
from django.db import transaction as db_tx
from django.urls import reverse
from django.utils import timezone

from apps.projects.models import Milestone
from apps.projects.services import transition

from . import paystack
from .fees import calculate_client_surcharge
from .models import LedgerEntry, Transaction, new_reference

log = logging.getLogger("apps.payments")
S = Milestone.Status


def _finalize_dispute_resolution(milestone_id, pending_status, final_status):
    from apps.disputes.models import Dispute

    Dispute.objects.filter(milestone_id=milestone_id, status=pending_status).update(
        status=final_status, resolved_at=timezone.now()
    )


# --- Funding ---------------------------------------------------------------
def start_funding(milestone, client):
    """Create a pending funding Transaction and return Paystack's checkout URL."""
    for _ in range(3):
        try:
            with db_tx.atomic():
                locked_milestone = Milestone.objects.select_for_update().get(pk=milestone.pk)
                if locked_milestone.status == S.FUNDED:
                    return None
                if locked_milestone.status != S.PENDING_FUNDING:
                    raise ValueError("Milestone is not awaiting funding")
                pending_txn = (
                    locked_milestone.transactions.select_for_update()
                    .filter(kind=Transaction.Kind.FUNDING, status=Transaction.Status.PENDING)
                    .order_by("-created_at")
                    .first()
                )
                if pending_txn is None:
                    client_fee_amount = calculate_client_surcharge(
                        locked_milestone.amount, locked_milestone.project.currency
                    )
                    txn = Transaction.objects.create(
                        milestone=locked_milestone,
                        initiated_by=client,
                        kind=Transaction.Kind.FUNDING,
                        reference=new_reference("VPF"),
                        amount=locked_milestone.amount + client_fee_amount,
                        principal_amount=locked_milestone.amount,
                        client_fee_amount=client_fee_amount,
                        currency=locked_milestone.project.currency,
                    )
                    pending_reference = None
                else:
                    pending_reference = pending_txn.reference
        except IntegrityError as exc:
            raise ValueError("A funding attempt is already in progress") from exc

        if pending_reference is None:
            break
        existing_txn = confirm_funding(pending_reference)
        if existing_txn.status == Transaction.Status.SUCCESS:
            return None
        if existing_txn.status not in (
            Transaction.Status.FAILED,
            Transaction.Status.ABANDONED,
        ):
            raise ValueError("The previous payment is still being processed. Try again shortly.")
    else:
        raise ValueError("Could not safely start a new payment. Please try again.")

    try:
        data = paystack.initialize_transaction(
            email=client.email,
            amount=txn.amount,
            reference=txn.reference,
            currency=txn.currency,
            callback_url=settings.SITE_URL + reverse("payments:callback"),
            metadata={
                "milestone_id": locked_milestone.pk,
                "project_id": locked_milestone.project_id,
                "kind": "funding",
                "principal_amount": txn.principal_amount,
                "client_fee_amount": txn.client_fee_amount,
            },
        )
    except paystack.PaystackError as exc:
        txn.status = Transaction.Status.FAILED
        txn.gateway_response = exc.response or {"error": str(exc)}
        txn.save(update_fields=["status", "gateway_response", "updated_at"])
        raise
    txn.paystack_access_code = data.get("access_code", "")
    txn.save(update_fields=["paystack_access_code", "updated_at"])
    return data["authorization_url"]


def confirm_funding(reference, data=None):
    """Mark a funding transaction successful. Safe to call many times.

    `data` is the Paystack transaction object (from webhook or verify). If not
    given we call verify ourselves.
    """
    if data is None:
        data = paystack.verify_transaction(reference)
    with db_tx.atomic():
        txn = Transaction.objects.select_for_update().get(
            reference=reference, kind=Transaction.Kind.FUNDING
        )
        if txn.status == Transaction.Status.SUCCESS:
            return txn  # already processed
        paystack_status = data.get("status")
        if paystack_status in {"failed", "abandoned"}:
            txn.status = (
                Transaction.Status.ABANDONED
                if paystack_status == "abandoned"
                else Transaction.Status.FAILED
            )
            txn.gateway_response = data
            txn.save(update_fields=["status", "gateway_response", "updated_at"])
            return txn
        if paystack_status != "success":
            txn.gateway_response = data
            txn.save(update_fields=["gateway_response", "updated_at"])
            return txn
        # Never trust the amount from the client; check what Paystack actually charged.
        if int(data.get("amount", 0)) != txn.amount or data.get("currency") != txn.currency:
            txn.gateway_response = data
            txn.save(update_fields=["gateway_response", "updated_at"])
            log.error("Amount/currency mismatch on %s", reference)
            return txn
        fees = int(data.get("fees") or 0)
        if fees < 0:
            raise ValueError(f"Paystack returned a negative fee for {reference}")
        txn.status = Transaction.Status.SUCCESS
        txn.paystack_id = str(data.get("id", ""))
        txn.fees = fees
        txn.gateway_response = data
        txn.save()
        LedgerEntry.objects.create(
            milestone=txn.milestone,
            transaction=txn,
            entry_type=LedgerEntry.EntryType.ESCROW_IN,
            amount=txn.principal_amount or txn.milestone.amount,
        )
        if txn.fees > txn.client_fee_amount:
            from apps.core.notifications import queue_provider_fee_shortfall_notice

            queue_provider_fee_shortfall_notice(txn)
        transition(txn.milestone_id, S.FUNDED, note=f"Funded via Paystack ({reference})")
    return txn


# --- Release ---------------------------------------------------------------
def release_milestone(milestone_id, actor=None):
    """Approved milestone -> transfer to the freelancer's default payout account."""
    with db_tx.atomic():
        m = transition(milestone_id, S.RELEASING, actor=actor, note="Payout started")
        account = m.project.freelancer.default_payout_account if m.project.freelancer else None
        if account is None:
            raise ValueError("Freelancer has no payout account")
        if account.currency != m.project.currency:
            raise ValueError("Payout account currency does not match the project currency")
        if settings.PAYOUT_MODE == "paystack" and not account.paystack_recipient_code:
            raise ValueError("Freelancer payout account has no Paystack recipient")
        if m.escrow_balance < m.amount:
            raise ValueError("Escrow balance is lower than the milestone amount")
        txn = Transaction.objects.create(
            milestone=m,
            initiated_by=actor,
            payout_account=account,
            payout_recipient_code=account.paystack_recipient_code,
            kind=Transaction.Kind.PAYOUT,
            reference=new_reference("VPP"),
            amount=m.amount,
            principal_amount=m.amount,
            currency=m.project.currency,
            simulated=settings.PAYOUT_MODE != "paystack",
        )

    if txn.simulated:
        return complete_payout(txn.reference, {"status": "success", "simulated": True})

    try:
        data = paystack.initiate_transfer(
            amount=txn.amount,
            recipient_code=account.paystack_recipient_code,
            reference=txn.reference,
            reason=f"Who You Know: {m.title}"[:100],
            currency=txn.currency,
        )
    except paystack.PaystackError as exc:
        fail_payout(txn.reference, {"error": str(exc), **exc.response})
        raise
    txn.paystack_transfer_code = data.get("transfer_code", "")
    txn.paystack_id = str(data.get("id", ""))
    txn.gateway_response = data
    txn.save(
        update_fields=[
            "paystack_transfer_code",
            "paystack_id",
            "gateway_response",
            "updated_at",
        ]
    )
    # Final state arrives via transfer.success / transfer.failed webhooks.
    return txn


def complete_payout(reference, data):
    with db_tx.atomic():
        txn = Transaction.objects.select_for_update().get(
            reference=reference, kind=Transaction.Kind.PAYOUT
        )
        if txn.status in (Transaction.Status.SUCCESS, Transaction.Status.REVERSED):
            return txn
        txn.status = Transaction.Status.SUCCESS
        txn.gateway_response = data
        txn.save()
        LedgerEntry.objects.create(
            milestone=txn.milestone,
            transaction=txn,
            entry_type=LedgerEntry.EntryType.PAYOUT,
            amount=-txn.amount,
        )
        transition(
            txn.milestone_id,
            S.RELEASED,
            note="Simulated payout" if txn.simulated else "Transfer successful",
        )
        from apps.disputes.models import Dispute

        _finalize_dispute_resolution(
            txn.milestone_id,
            Dispute.Status.PENDING_RELEASE,
            Dispute.Status.RESOLVED_RELEASE,
        )
    return txn


def fail_payout(reference, data, reversed_=False):
    with db_tx.atomic():
        txn = Transaction.objects.select_for_update().get(
            reference=reference, kind=Transaction.Kind.PAYOUT
        )
        if txn.status in (Transaction.Status.FAILED, Transaction.Status.REVERSED):
            return txn
        was_success = txn.status == Transaction.Status.SUCCESS
        txn.status = (
            Transaction.Status.REVERSED if reversed_ or was_success else Transaction.Status.FAILED
        )
        txn.gateway_response = data
        txn.save()
        if was_success:
            # Reversal after success: put the money back in escrow with a new row.
            back = Transaction.objects.create(
                milestone=txn.milestone,
                kind=Transaction.Kind.FUNDING,
                status=Transaction.Status.SUCCESS,
                reference=new_reference("VPR"),
                amount=txn.amount,
                principal_amount=txn.principal_amount or txn.amount,
                currency=txn.currency,
                gateway_response={"reversal_of": reference},
            )
            LedgerEntry.objects.create(
                milestone=txn.milestone,
                transaction=back,
                entry_type=LedgerEntry.EntryType.ESCROW_IN,
                amount=txn.principal_amount or txn.amount,
            )
            transition(
                txn.milestone_id,
                S.APPROVED,
                note="Payout reversed; funds restored to escrow",
                released_at=None,
            )
            from apps.disputes.models import Dispute

            Dispute.objects.filter(
                milestone_id=txn.milestone_id,
                status=Dispute.Status.RESOLVED_RELEASE,
            ).update(status=Dispute.Status.PENDING_RELEASE, resolved_at=None)
        else:
            transition(txn.milestone_id, S.APPROVED, note=f"Transfer {txn.status}; can be retried")
    return txn


# --- Refunds ---------------------------------------------------------------
def refund_milestone(milestone_id, actor=None, note="", refund_client_fee=False):
    with db_tx.atomic():
        m = Milestone.objects.select_for_update().get(pk=milestone_id)
        previous_refund = m.transactions.filter(kind=Transaction.Kind.REFUND).first()
        if previous_refund:
            if previous_refund.status == Transaction.Status.SUCCESS:
                return previous_refund
            if previous_refund.status == Transaction.Status.PENDING:
                raise ValueError("A refund is already being processed")
            fee_to_refund = previous_refund.client_fee_amount
        else:
            fee_to_refund = 0
        funding = (
            m.transactions.filter(kind=Transaction.Kind.FUNDING, status=Transaction.Status.SUCCESS)
            .exclude(reference__startswith="VPR_")
            .first()
        )
        if funding is None:
            raise ValueError("No successful funding to refund")
        amount = m.escrow_balance
        if amount <= 0:
            raise ValueError("There is no escrow balance to refund")
        if refund_client_fee and not previous_refund:
            fee_to_refund = funding.client_fee_amount
        if fee_to_refund and funding.client_fee_amount < fee_to_refund:
            raise ValueError("Refund surcharge exceeds the client-paid surcharge")
        try:
            with db_tx.atomic():
                txn = Transaction.objects.create(
                    milestone=m,
                    initiated_by=actor,
                    kind=Transaction.Kind.REFUND,
                    reference=new_reference("VPX"),
                    amount=amount + fee_to_refund,
                    principal_amount=amount,
                    client_fee_amount=fee_to_refund,
                    currency=funding.currency,
                    simulated=settings.PAYOUT_MODE != "paystack",
                )
        except IntegrityError as exc:
            raise ValueError("A refund is already being processed") from exc
    if txn.simulated:
        return complete_refund(
            txn.reference, {"status": "processed", "simulated": True}, actor=actor, note=note
        )
    try:
        data = paystack.create_refund(transaction_reference=funding.reference, amount=txn.amount)
    except paystack.PaystackError as exc:
        txn.gateway_response = exc.response or {"error": str(exc)}
        txn.save(update_fields=["gateway_response", "updated_at"])
        raise
    txn.paystack_id = str(data.get("id", ""))
    txn.gateway_response = data
    txn.save(update_fields=["paystack_id", "gateway_response", "updated_at"])
    if data.get("status") in {"failed", "rejected"}:
        return fail_refund(txn.reference, data)
    if data.get("status") in {"processed", "success"}:
        return complete_refund(txn.reference, data, actor=actor, note=note)
    return txn


def fail_refund(reference, data):
    with db_tx.atomic():
        txn = Transaction.objects.select_for_update().get(
            reference=reference, kind=Transaction.Kind.REFUND
        )
        if txn.status in (Transaction.Status.SUCCESS, Transaction.Status.FAILED):
            return txn
        txn.status = Transaction.Status.FAILED
        txn.gateway_response = data
        txn.save(update_fields=["status", "gateway_response", "updated_at"])
        from apps.disputes.models import Dispute

        Dispute.objects.filter(
            milestone_id=txn.milestone_id, status=Dispute.Status.PENDING_REFUND
        ).update(status=Dispute.Status.REFUND_FAILED)
    return txn


def complete_refund(reference, data, actor=None, note=""):
    with db_tx.atomic():
        txn = Transaction.objects.select_for_update().get(
            reference=reference, kind=Transaction.Kind.REFUND
        )
        if txn.status == Transaction.Status.SUCCESS:
            return txn
        if txn.status == Transaction.Status.REVERSED:
            return txn
        txn.status = Transaction.Status.SUCCESS
        txn.gateway_response = data
        txn.save()
        LedgerEntry.objects.create(
            milestone=txn.milestone,
            transaction=txn,
            entry_type=LedgerEntry.EntryType.REFUND,
            amount=-(txn.principal_amount or txn.amount),
        )
        transition(txn.milestone_id, S.REFUNDED, actor=actor, note=note or "Refunded to client")
        from apps.disputes.models import Dispute

        Dispute.objects.filter(
            milestone_id=txn.milestone_id,
            status__in=[Dispute.Status.PENDING_REFUND, Dispute.Status.REFUND_FAILED],
        ).update(status=Dispute.Status.RESOLVED_REFUND, resolved_at=timezone.now())
    return txn


def _validate_reconciliation_result(txn, data):
    if txn.kind == Transaction.Kind.PAYOUT and str(data.get("reference", "")) != txn.reference:
        raise ValueError("Paystack reconciliation reference does not match the transaction")
    try:
        amount = int(data.get("amount", 0))
    except (TypeError, ValueError) as exc:
        raise ValueError("Paystack reconciliation returned an invalid amount") from exc
    if amount != txn.amount:
        raise ValueError("Paystack reconciliation amount does not match the transaction")
    if data.get("currency") != txn.currency:
        raise ValueError("Paystack reconciliation currency does not match the transaction")
    if txn.kind == Transaction.Kind.REFUND:
        funding = (
            txn.milestone.transactions.filter(
                kind=Transaction.Kind.FUNDING, status=Transaction.Status.SUCCESS
            )
            .exclude(reference__startswith="VPR_")
            .first()
        )
        source = data.get("transaction")
        if isinstance(source, dict):
            source = source.get("reference") or source.get("id")
        if (
            source is not None
            and funding
            and str(source)
            not in {
                funding.reference,
                funding.paystack_id,
            }
        ):
            raise ValueError("Paystack refund belongs to a different funding transaction")


def _find_refund_for_transaction(txn):
    funding = (
        txn.milestone.transactions.filter(
            kind=Transaction.Kind.FUNDING, status=Transaction.Status.SUCCESS
        )
        .exclude(reference__startswith="VPR_")
        .first()
    )
    if funding is None or not funding.paystack_id:
        raise ValueError("Cannot reconcile refund without a confirmed Paystack funding ID")

    start = (txn.created_at - timedelta(days=1)).date().isoformat()
    end = timezone.now().date().isoformat()
    for page in range(1, 21):
        refunds = paystack.list_refunds(
            from_date=start,
            to_date=end,
            page=page,
            per_page=100,
        )
        if not isinstance(refunds, list):
            raise ValueError("Paystack refund list returned an unexpected response")
        matches = []
        for refund in refunds:
            source = refund.get("transaction")
            if isinstance(source, dict):
                source = source.get("reference") or source.get("id")
            if str(source) in {funding.reference, funding.paystack_id}:
                matches.append(refund)
        if len(matches) > 1:
            raise ValueError("Multiple Paystack refunds match this funding transaction")
        if matches:
            refund_id = matches[0].get("id")
            if not refund_id:
                raise ValueError("Matching Paystack refund has no provider ID")
            return paystack.fetch_refund(refund_id)
        if len(refunds) < 100:
            break
    return None


def _record_reconciliation(txn, data=None, error=""):
    updates = {
        "last_reconciled_at": timezone.now(),
        "reconciliation_error": error,
        "updated_at": timezone.now(),
    }
    if data is not None:
        updates["gateway_response"] = data
    Transaction.objects.filter(pk=txn.pk).update(**updates)


def reconcile_provider_transaction(transaction_id):
    txn = Transaction.objects.select_related("milestone").get(pk=transaction_id)
    if txn.kind == Transaction.Kind.PAYOUT:
        if txn.status not in {Transaction.Status.PENDING, Transaction.Status.SUCCESS}:
            raise ValueError("Only pending or recently successful payouts can be reconciled")
    elif txn.kind == Transaction.Kind.REFUND and txn.status == Transaction.Status.PENDING:
        pass
    else:
        raise ValueError(
            "Only pending refunds and pending/recent successful payouts can be reconciled"
        )

    try:
        if txn.kind == Transaction.Kind.PAYOUT:
            data = paystack.verify_transfer(txn.reference)
        elif txn.paystack_id:
            data = paystack.fetch_refund(txn.paystack_id)
        else:
            data = _find_refund_for_transaction(txn)
            if data is None:
                raise ValueError(
                    "No matching Paystack refund was found; transaction remains pending"
                )

        _validate_reconciliation_result(txn, data)
        status = data.get("status")
        if txn.kind == Transaction.Kind.PAYOUT:
            if status == "success":
                txn = complete_payout(txn.reference, data)
            elif status == "failed":
                txn = fail_payout(txn.reference, data)
            elif status == "reversed":
                txn = fail_payout(txn.reference, data, reversed_=True)
            elif status not in {"pending", "otp", "received", "processing"}:
                raise ValueError(f"Unrecognized Paystack transfer status: {status!r}")
        elif status in {"processed", "success"}:
            txn = complete_refund(txn.reference, data)
        elif status in {"failed", "rejected"}:
            txn = fail_refund(txn.reference, data)
        elif status not in {"pending", "processing", "needs_attention"}:
            raise ValueError(f"Unrecognized Paystack refund status: {status!r}")
        _record_reconciliation(txn, data)
    except (ValueError, paystack.PaystackError) as exc:
        _record_reconciliation(txn, error=str(exc))
        raise

    txn.refresh_from_db()
    return txn
