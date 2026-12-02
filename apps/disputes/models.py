from django.conf import settings
from django.db import models


class Dispute(models.Model):
    class Status(models.TextChoices):
        OPEN = "open", "Open"
        PENDING_RELEASE = "pending_release", "Release pending"
        PENDING_REFUND = "pending_refund", "Refund pending"
        REFUND_FAILED = "refund_failed", "Refund failed — review required"
        RESOLVED_RELEASE = "resolved_release", "Resolved — paid to freelancer"
        RESOLVED_REFUND = "resolved_refund", "Resolved — refunded to client"
        WITHDRAWN = "withdrawn", "Withdrawn"

    milestone = models.ForeignKey(
        "projects.Milestone", on_delete=models.PROTECT, related_name="disputes"
    )
    raised_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="disputes_raised"
    )
    reason = models.TextField()
    response_note = models.TextField(blank=True)
    responded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="disputes_responded",
    )
    responded_at = models.DateTimeField(null=True, blank=True)
    status = models.CharField(
        max_length=20, choices=Status.choices, default=Status.OPEN, db_index=True
    )
    resolution_note = models.TextField(blank=True)
    resolved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="disputes_resolved",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    resolved_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["milestone"],
                condition=models.Q(status="open"),
                name="one_open_dispute_per_milestone",
            )
        ]
