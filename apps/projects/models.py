import secrets

from django.conf import settings
from django.db import models
from django.db.models import Sum
from django.urls import reverse


def _invite_code():
    return secrets.token_urlsafe(8)


class Project(models.Model):
    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        ACTIVE = "active", "Active"
        COMPLETED = "completed", "Completed"
        CANCELLED = "cancelled", "Cancelled"

    client = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="client_projects"
    )
    freelancer = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="freelancer_projects",
        null=True,
        blank=True,
    )
    title = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    currency = models.CharField(max_length=3, default="GHS")
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.DRAFT)
    invite_code = models.CharField(max_length=20, unique=True, default=_invite_code)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return self.title

    def get_absolute_url(self):
        return reverse("projects:detail", args=[self.pk])

    @property
    def total_amount(self):
        return self.milestones.aggregate(t=Sum("amount"))["t"] or 0

    def is_party(self, user):
        return user.pk in (self.client_id, self.freelancer_id)


class Milestone(models.Model):
    """A unit of work with its own escrow. `amount` is in the minor unit (pesewas/kobo)."""

    class Status(models.TextChoices):
        PENDING_FUNDING = "pending_funding", "Awaiting funding"
        FUNDED = "funded", "Funded (in escrow)"
        SUBMITTED = "submitted", "Submitted for review"
        APPROVED = "approved", "Approved"
        RELEASING = "releasing", "Payout in progress"
        RELEASED = "released", "Paid out"
        DISPUTED = "disputed", "Disputed (frozen)"
        REFUNDED = "refunded", "Refunded"
        CANCELLED = "cancelled", "Cancelled"

    # Allowed state transitions. Anything not listed is rejected by services.transition().
    TRANSITIONS = {
        Status.PENDING_FUNDING: {Status.FUNDED, Status.CANCELLED},
        Status.FUNDED: {Status.SUBMITTED, Status.DISPUTED, Status.REFUNDED},
        Status.SUBMITTED: {
            Status.APPROVED,
            Status.FUNDED,
            Status.DISPUTED,
        },  # FUNDED = changes requested
        Status.APPROVED: {Status.RELEASING},
        Status.RELEASING: {Status.RELEASED, Status.APPROVED},  # back to APPROVED if transfer fails
        Status.DISPUTED: {Status.APPROVED, Status.REFUNDED, Status.FUNDED},
        Status.RELEASED: {Status.APPROVED},  # payout reversal restores funds to escrow
        Status.REFUNDED: set(),
        Status.CANCELLED: set(),
    }

    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="milestones")
    order = models.PositiveSmallIntegerField(default=1)
    title = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    amount = models.PositiveBigIntegerField(help_text="Minor units, e.g. pesewas")
    due_date = models.DateField(null=True, blank=True)
    status = models.CharField(
        max_length=20, choices=Status.choices, default=Status.PENDING_FUNDING, db_index=True
    )
    submission_note = models.TextField(blank=True)
    submission_link = models.URLField(blank=True)
    review_note = models.TextField(blank=True)
    funded_at = models.DateTimeField(null=True, blank=True)
    submitted_at = models.DateTimeField(null=True, blank=True)
    approved_at = models.DateTimeField(null=True, blank=True)
    released_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["project", "order"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(amount__gt=0),
                name="milestone_amount_positive",
            )
        ]

    def __str__(self):
        return f"{self.project} · {self.title}"

    @property
    def amount_major(self):
        return self.amount / 100

    @property
    def escrow_balance(self):
        return self.ledger_entries.aggregate(t=Sum("amount"))["t"] or 0

    def can_transition_to(self, new_status):
        return new_status in self.TRANSITIONS.get(self.status, set())


class ActivityLog(models.Model):
    """Append-only audit trail of every state change on a milestone."""

    milestone = models.ForeignKey(Milestone, on_delete=models.CASCADE, related_name="activity")
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True
    )
    from_status = models.CharField(max_length=20, blank=True)
    to_status = models.CharField(max_length=20)
    note = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
