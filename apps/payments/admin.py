from django.contrib import admin

from .models import LedgerEntry, Transaction, WebhookEvent


class ReadOnly(admin.ModelAdmin):
    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Transaction)
class TransactionAdmin(ReadOnly):
    list_display = ("reference", "kind", "status", "amount", "currency", "simulated", "created_at")
    list_filter = ("kind", "status", "simulated")
    search_fields = ("reference", "paystack_access_code", "paystack_transfer_code")


@admin.register(LedgerEntry)
class LedgerAdmin(ReadOnly):
    list_display = ("milestone", "entry_type", "amount", "created_at")


@admin.register(WebhookEvent)
class WebhookAdmin(ReadOnly):
    list_display = ("dedupe_key", "event", "processed_at", "error", "received_at")
    list_filter = ("event",)
