from django.contrib import admin
from django.contrib.auth.admin import UserAdmin

from .models import PayoutAccount, User


@admin.register(User)
class VaultUserAdmin(UserAdmin):
    fieldsets = UserAdmin.fieldsets + (("VaultPay", {"fields": ("role", "phone")}),)
    list_display = ("username", "email", "role", "is_staff")
    list_filter = ("role", "is_staff")


@admin.register(PayoutAccount)
class PayoutAccountAdmin(admin.ModelAdmin):
    list_display = (
        "user",
        "kind",
        "bank_name",
        "account_name",
        "paystack_recipient_code",
        "is_default",
    )
