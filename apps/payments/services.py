"""Money flows: fund -> hold in escrow -> release (transfer) or refund.

Rules:
* Money state only changes on a *confirmed* signal from Paystack (verify call
  or signed webhook), never on a redirect alone.
* Every confirmation is idempotent: the Transaction row is locked and checked
  before anything is written, so a webhook and a callback racing each other
  (or Paystack retrying) can't double-credit escrow.
"""

import logging

from django.conf import settings
from django.db import IntegrityError
from django.db import transaction as db_tx
from django.urls import reverse
from django.utils import timezone

from apps.projects.models import Milestone
from apps.projects.services import transition

from . import paystack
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
                    txn = Transaction.objects.create(
                        milestone=locked_milestone,
                        initiated_by=client,
                        kind=Transaction.Kind.FUNDING,
                        reference=new_reference("VPF"),
                        amount=locked_milestone.amount,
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
        txn.status = Transaction.Status.SUCCESS
        txn.paystack_id = str(data.get("id", ""))
        txn.fees = int(data.get("fees") or 0)
        txn.gateway_response = data
        txn.save()
        LedgerEntry.objects.create(
            milestone=txn.milestone,
            transaction=txn,
            entry_type=LedgerEntry.EntryType.ESCROW_IN,
            amount=txn.amount,
        )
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
            reason=f"VaultPay: {m.title}"[:100],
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
                currency=txn.currency,
                gateway_response={"reversal_of": reference},
            )
            LedgerEntry.objects.create(
                milestone=txn.milestone,
                transaction=back,
                entry_type=LedgerEntry.EntryType.ESCROW_IN,
                amount=txn.amount,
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
def refund_milestone(milestone_id, actor=None, note=""):
    with db_tx.atomic():
        m = Milestone.objects.select_for_update().get(pk=milestone_id)
        previous_refund = m.transactions.filter(kind=Transaction.Kind.REFUND).first()
        if previous_refund:
            if previous_refund.status == Transaction.Status.SUCCESS:
                return previous_refund
            if previous_refund.status == Transaction.Status.PENDING:
                raise ValueError("A refund is already being processed")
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
        try:
            with db_tx.atomic():
                txn = Transaction.objects.create(
                    milestone=m,
                    initiated_by=actor,
                    kind=Transaction.Kind.REFUND,
                    reference=new_reference("VPX"),
                    amount=amount,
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
            amount=-txn.amount,
        )
        transition(txn.milestone_id, S.REFUNDED, actor=actor, note=note or "Refunded to client")
        from apps.disputes.models import Dispute

        Dispute.objects.filter(
            milestone_id=txn.milestone_id,
            status__in=[Dispute.Status.PENDING_REFUND, Dispute.Status.REFUND_FAILED],
        ).update(status=Dispute.Status.RESOLVED_REFUND, resolved_at=timezone.now())
    return txn
