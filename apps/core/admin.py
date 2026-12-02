from django.contrib import admin, messages
from django.utils import timezone

from .models import EmailOutbox


@admin.register(EmailOutbox)
class EmailOutboxAdmin(admin.ModelAdmin):
    list_display = ("kind", "recipient", "status", "attempts", "created_at", "sent_at")
    list_filter = ("kind", "status")
    search_fields = ("recipient", "dedupe_key")
    readonly_fields = (
        "dedupe_key",
        "kind",
        "recipient",
        "subject",
        "body",
        "status",
        "attempts",
        "claimed_at",
        "sent_at",
        "last_error",
        "created_at",
    )
    actions = ("retry_failed_emails",)

    def has_delete_permission(self, request, obj=None):
        return False

    @admin.action(description="Retry selected failed emails")
    def retry_failed_emails(self, request, queryset):
        count = queryset.filter(status=EmailOutbox.Status.FAILED).update(
            status=EmailOutbox.Status.PENDING,
            attempts=0,
            next_attempt_at=timezone.now(),
            claimed_at=None,
            last_error="",
        )
        self.message_user(request, f"Queued {count} failed email(s) for retry.", messages.SUCCESS)
