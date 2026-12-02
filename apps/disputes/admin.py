from django.contrib import admin, messages
from django.db import transaction
from django.urls import reverse
from django.utils.html import format_html_join

from apps.payments import paystack
from apps.payments.models import Transaction
from apps.payments.services import refund_milestone

from .models import Dispute


@admin.register(Dispute)
class DisputeAdmin(admin.ModelAdmin):
    list_display = ("milestone", "raised_by", "status", "created_at")
    list_filter = ("status",)
    readonly_fields = (
        "milestone",
        "raised_by",
        "reason",
        "response_note",
        "responded_by",
        "responded_at",
        "status",
        "resolution_note",
        "resolved_by",
        "created_at",
        "resolved_at",
        "related_transactions",
    )
    actions = ("retry_failed_refunds",)

    @admin.display(description="Related transactions")
    def related_transactions(self, obj):
        return (
            format_html_join(
                ", ",
                '<a href="{}">{}</a> ({})',
                (
                    (
                        reverse("admin:payments_transaction_change", args=[txn.pk]),
                        txn.reference,
                        txn.status,
                    )
                    for txn in obj.milestone.transactions.all()
                ),
            )
            or "None"
        )

    @admin.action(description="Retry failed refunds after Paystack review")
    def retry_failed_refunds(self, request, queryset):
        started = 0
        failed_again = 0
        failures = []
        for dispute_id in queryset.values_list("pk", flat=True):
            try:
                with transaction.atomic():
                    dispute = Dispute.objects.select_for_update().get(
                        pk=dispute_id, status=Dispute.Status.REFUND_FAILED
                    )
                    latest_refund = dispute.milestone.transactions.filter(
                        kind=Transaction.Kind.REFUND
                    ).first()
                    if latest_refund is None or latest_refund.status != Transaction.Status.FAILED:
                        raise ValueError("The latest refund is not confirmed as failed")
                    dispute.status = Dispute.Status.PENDING_REFUND
                    dispute.save(update_fields=["status"])

                refund = refund_milestone(
                    dispute.milestone_id,
                    actor=request.user,
                    note=dispute.resolution_note,
                )
                if refund.status == Transaction.Status.FAILED:
                    failed_again += 1
                else:
                    started += 1
            except Dispute.DoesNotExist:
                failures.append(f"Dispute {dispute_id} is no longer eligible for retry.")
            except (ValueError, paystack.PaystackError) as exc:
                failures.append(f"Dispute {dispute_id}: {exc}")

        if started:
            self.message_user(
                request, f"Started {started} failed-refund retry/retries.", messages.SUCCESS
            )
        if failed_again:
            self.message_user(
                request,
                f"{failed_again} refund retry/retries failed again; review the Paystack response.",
                messages.WARNING,
            )
        if failures:
            self.message_user(request, " ".join(failures), messages.ERROR)
        if not started and not failed_again and not failures:
            self.message_user(request, "No selected disputes have a confirmed failed refund.")
