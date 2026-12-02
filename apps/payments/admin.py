from django.contrib import admin, messages

from . import paystack, services
from .models import LedgerEntry, Transaction, WebhookEvent
from .webhooks import process_webhook_event


class ReadOnly(admin.ModelAdmin):
    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


class ReadOnlyWithActions(ReadOnly):
    def has_change_permission(self, request, obj=None):
        return True

    def get_readonly_fields(self, request, obj=None):
        return [field.name for field in self.model._meta.concrete_fields]


@admin.register(Transaction)
class TransactionAdmin(ReadOnlyWithActions):
    list_display = (
        "reference",
        "kind",
        "status",
        "amount",
        "principal_amount",
        "client_fee_amount",
        "fees",
        "currency",
        "simulated",
        "last_reconciled_at",
        "created_at",
    )
    list_filter = ("kind", "status", "simulated")
    search_fields = ("reference", "paystack_access_code", "paystack_transfer_code")
    actions = ("reconcile_pending_movements",)

    @admin.action(description="Reconcile selected pending movements with Paystack")
    def reconcile_pending_movements(self, request, queryset):
        checked = 0
        errors = []
        for transaction_id in queryset.values_list("pk", flat=True):
            try:
                services.reconcile_provider_transaction(transaction_id)
                checked += 1
            except (ValueError, paystack.PaystackError) as exc:
                errors.append(f"Transaction {transaction_id}: {exc}")
        if checked:
            self.message_user(request, f"Reconciled {checked} transaction(s).", messages.SUCCESS)
        if errors:
            self.message_user(request, " ".join(errors), messages.ERROR)
        if not checked and not errors:
            self.message_user(request, "No selected transactions needed reconciliation.")


@admin.register(LedgerEntry)
class LedgerAdmin(ReadOnly):
    list_display = ("milestone", "entry_type", "amount", "created_at")


@admin.register(WebhookEvent)
class WebhookAdmin(ReadOnlyWithActions):
    list_display = ("dedupe_key", "event", "attempts", "processed_at", "error", "received_at")
    list_filter = ("event",)
    actions = ("retry_unprocessed_events",)

    @admin.action(description="Retry selected unprocessed webhook events")
    def retry_unprocessed_events(self, request, queryset):
        processed = 0
        failed = 0
        for event_id in queryset.filter(processed_at__isnull=True).values_list("pk", flat=True):
            if process_webhook_event(event_id):
                processed += 1
            else:
                failed += 1
        if processed:
            self.message_user(request, f"Processed {processed} webhook event(s).")
        if failed:
            self.message_user(
                request,
                f"{failed} webhook event(s) still fail; inspect their errors and retry later.",
                level=messages.ERROR,
            )
        if not processed and not failed:
            self.message_user(request, "No selected events need processing.")
