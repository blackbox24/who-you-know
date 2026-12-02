from django.contrib.auth.models import AbstractUser
from django.db import models


class User(AbstractUser):
    class Role(models.TextChoices):
        CLIENT = "client", "Client"
        FREELANCER = "freelancer", "Freelancer"

    email = models.EmailField(unique=True)
    role = models.CharField(max_length=20, choices=Role.choices, default=Role.CLIENT)
    phone = models.CharField(max_length=20, blank=True)

    @property
    def is_client(self):
        return self.role == self.Role.CLIENT

    @property
    def is_freelancer(self):
        return self.role == self.Role.FREELANCER

    @property
    def default_payout_account(self):
        return self.payout_accounts.filter(is_default=True).first()


class PayoutAccount(models.Model):
    """Where a freelancer gets paid. One Paystack transfer recipient per row."""

    class Kind(models.TextChoices):
        # Paystack recipient "type" values
        MOBILE_MONEY = "mobile_money", "Mobile money"
        GHIPSS = "ghipss", "Bank account (Ghana)"
        NUBAN = "nuban", "Bank account (Nigeria)"

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="payout_accounts")
    kind = models.CharField(max_length=20, choices=Kind.choices)
    bank_code = models.CharField(max_length=20, help_text="Bank or telco code from Paystack /bank")
    bank_name = models.CharField(max_length=100, blank=True)
    account_number = models.CharField(max_length=30)
    account_name = models.CharField(max_length=150)
    currency = models.CharField(max_length=3, default="GHS")
    paystack_recipient_code = models.CharField(max_length=50, blank=True)
    is_default = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["user"],
                condition=models.Q(is_default=True),
                name="one_default_payout_account",
            ),
            models.UniqueConstraint(
                fields=["paystack_recipient_code"],
                condition=~models.Q(paystack_recipient_code=""),
                name="unique_paystack_recipient_code",
            ),
        ]

    def __str__(self):
        return f"{self.account_name} · {self.bank_name or self.bank_code} ****{self.account_number[-4:]}"
