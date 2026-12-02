from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db.models import Sum
from django.utils import timezone

from apps.core.models import EmailOutbox
from apps.core.notifications import dispatch_due_emails
from apps.payments import paystack
from apps.projects.models import Milestone


class Command(BaseCommand):
    help = "Compare Paystack available balance with outstanding Who You Know escrow liabilities."

    def handle(self, *args, **options):
        try:
            balances = paystack.fetch_balance()
        except paystack.PaystackError as exc:
            raise CommandError(f"Could not fetch Paystack balance: {exc}") from exc
        if not isinstance(balances, list):
            raise CommandError("Paystack returned an unexpected balance response.")

        matching_balances = [
            item for item in balances if item.get("currency") == settings.WHO_YOU_KNOW_CURRENCY
        ]
        if len(matching_balances) > 1:
            raise CommandError("Paystack returned duplicate balances for the configured currency.")
        try:
            provider_balance = int(matching_balances[0]["balance"]) if matching_balances else 0
        except (KeyError, TypeError, ValueError) as exc:
            raise CommandError("Paystack returned an invalid balance.") from exc
        escrow_balances = (
            Milestone.objects.filter(project__currency=settings.WHO_YOU_KNOW_CURRENCY)
            .annotate(balance=Sum("ledger_entries__amount"))
            .values_list("balance", flat=True)
        )
        per_milestone = [balance or 0 for balance in escrow_balances]
        negative_balances = sum(balance < 0 for balance in per_milestone)
        liabilities = sum(max(balance, 0) for balance in per_milestone)
        shortfall = max(liabilities - provider_balance, 0)
        self.stdout.write(
            f"currency={settings.WHO_YOU_KNOW_CURRENCY}, "
            f"provider_available={provider_balance}, escrow_liabilities={liabilities}, "
            f"shortfall={shortfall}, negative_milestones={negative_balances}"
        )

        if shortfall or negative_balances:
            dedupe_key = (
                f"paystack-balance-review:{settings.WHO_YOU_KNOW_CURRENCY}:"
                f"{timezone.localdate().isoformat()}"
            )
            if settings.OPS_EMAIL:
                EmailOutbox.objects.get_or_create(
                    dedupe_key=dedupe_key,
                    defaults={
                        "kind": "paystack-balance-review",
                        "recipient": settings.OPS_EMAIL,
                        "subject": "Paystack balance needs review",
                        "body": (
                            f"Currency: {settings.WHO_YOU_KNOW_CURRENCY}\n"
                            f"Paystack available balance: {provider_balance}\n"
                            f"Outstanding escrow liabilities: {liabilities}\n"
                            f"Shortfall: {shortfall}\n"
                            f"Milestones with negative ledger balances: {negative_balances}\n"
                            "Do not initiate payouts until the discrepancy is investigated."
                        ),
                    },
                )
                dispatch_due_emails()
            raise CommandError(
                "Paystack balance does not cover escrow liabilities; review required."
            )
