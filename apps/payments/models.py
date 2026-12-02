import uuid

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone


def new_reference(prefix):
    return f"{prefix}_{uuid.uuid4().hex[:20]}"


class Transaction(models.Model):
    """Every money movement we ask Paystack for: funding in, payout out, refund out."""

    class Kind(models.TextChoices):
        FUNDING = "funding", "Funding"
        PAYOUT = "payout", "Payout"
        REFUND = "refund", "Refund"

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        SUCCESS = "success", "Success"
        FAILED = "failed", "Failed"
        ABANDONED = "abandoned", "Abandoned"
        REVERSED = "reversed", "Reversed"

    milestone = models.ForeignKey(
        "projects.Milestone", on_delete=models.PROTECT, related_name="transactions"
    )
    initiated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="initiated_transactions",
    )
    payout_account = models.ForeignKey(
        "accounts.PayoutAccount",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="transactions",
    )
    payout_recipient_code = models.CharField(max_length=50, blank=True)
    kind = models.CharField(max_length=10, choices=Kind.choices)
    status = models.CharField(
        max_length=10, choices=Status.choices, default=Status.PENDING, db_index=True
    )
    # Our reference — also used as Paystack's idempotency key for transfers.
    reference = models.CharField(max_length=64, unique=True)
    amount = models.PositiveBigIntegerField(help_text="Minor units")
    principal_amount = models.PositiveBigIntegerField(default=0, help_text="Escrow principal")
    client_fee_amount = models.PositiveBigIntegerField(default=0, help_text="Client-paid surcharge")
    currency = models.CharField(max_length=3, default="GHS")
    paystack_id = models.CharField(max_length=50, blank=True)
    paystack_access_code = models.CharField(max_length=50, blank=True)
    paystack_transfer_code = models.CharField(max_length=50, blank=True)
    fees = models.PositiveBigIntegerField(default=0)
    simulated = models.BooleanField(default=False)
    gateway_response = models.JSONField(default=dict, blank=True)
    last_reconciled_at = models.DateTimeField(null=True, blank=True)
    reconciliation_error = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.CheckConstraint(condition=Q(amount__gt=0), name="transaction_amount_positive"),
            models.UniqueConstraint(
                fields=["milestone"],
                condition=Q(kind="funding", status="pending"),
                name="one_pending_funding_per_milestone",
            ),
            models.UniqueConstraint(
                fields=["milestone"],
                condition=Q(kind="refund", status="pending"),
                name="one_pending_refund_per_milestone",
            ),
        ]

    def __str__(self):
        return f"{self.kind} {self.reference} ({self.status})"


class LedgerEntry(models.Model):
    """Double-checkable escrow ledger. Sum of a milestone's entries = money held for it.

    Credits (+) when funding is confirmed; debits (-) when a payout or refund
    is confirmed. Rows are never edited or deleted.
    """

    class EntryType(models.TextChoices):
        ESCROW_IN = "escrow_in", "Funds received into escrow"
        PAYOUT = "payout", "Released to freelancer"
        REFUND = "refund", "Refunded to client"

    milestone = models.ForeignKey(
        "projects.Milestone", on_delete=models.PROTECT, related_name="ledger_entries"
    )
    transaction = models.OneToOneField(
        Transaction, on_delete=models.PROTECT, related_name="ledger_entry"
    )
    entry_type = models.CharField(max_length=20, choices=EntryType.choices)
    amount = models.BigIntegerField(help_text="Signed, minor units")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at"]
        constraints = [
            models.CheckConstraint(
                condition=(
                    Q(entry_type="escrow_in", amount__gt=0)
                    | Q(entry_type__in=["payout", "refund"], amount__lt=0)
                ),
                name="ledger_amount_matches_type",
            )
        ]


class WebhookEvent(models.Model):
    """Raw Paystack events, stored once. Paystack retries, so duplicates are expected."""

    event = models.CharField(max_length=60)
    # Paystack events have no top-level id; we derive one from event + data.id/reference.
    dedupe_key = models.CharField(max_length=150, unique=True)
    payload = models.JSONField()
    processed_at = models.DateTimeField(null=True, blank=True)
    error = models.TextField(blank=True)
    attempts = models.PositiveSmallIntegerField(default=0)
    next_attempt_at = models.DateTimeField(
        default=timezone.now, null=True, blank=True, db_index=True
    )
    received_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-received_at"]

    def __str__(self):
        return self.dedupe_key
