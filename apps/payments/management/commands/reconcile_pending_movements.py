from datetime import timedelta

from django.core.management.base import BaseCommand, CommandError
from django.db.models import Q
from django.utils import timezone

from apps.payments import paystack, services
from apps.payments.models import Transaction


class Command(BaseCommand):
    help = "Reconcile pending Paystack payouts/refunds and recent payouts for reversals."

    def add_arguments(self, parser):
        parser.add_argument(
            "--older-than-minutes",
            type=int,
            default=15,
            help="Only check transactions at least this old (default: 15).",
        )
        parser.add_argument("--limit", type=int, default=100)

    def handle(self, *args, **options):
        older_than = options["older_than_minutes"]
        limit = options["limit"]
        if older_than < 1:
            raise CommandError("--older-than-minutes must be at least 1.")
        if limit < 1:
            raise CommandError("--limit must be at least 1.")

        now = timezone.now()
        cutoff = now - timedelta(minutes=older_than)
        payout_reversal_cutoff = now - timedelta(days=30)
        pending = Q(
            kind__in=[Transaction.Kind.PAYOUT, Transaction.Kind.REFUND],
            status=Transaction.Status.PENDING,
            updated_at__lte=cutoff,
        )
        recent_successful_payouts = Q(
            kind=Transaction.Kind.PAYOUT,
            status=Transaction.Status.SUCCESS,
            created_at__gte=payout_reversal_cutoff,
            updated_at__lte=cutoff,
        )
        due_for_recheck = Q(last_reconciled_at__isnull=True) | Q(
            last_reconciled_at__lte=cutoff
        )
        transaction_ids = (
            Transaction.objects.filter(pending | recent_successful_payouts)
            .filter(due_for_recheck)
            .order_by("updated_at")
            .values_list("pk", flat=True)[:limit]
        )

        checked = 0
        resolved = 0
        pending_count = 0
        errors = []
        for transaction_id in transaction_ids:
            checked += 1
            try:
                txn = services.reconcile_provider_transaction(transaction_id)
            except (ValueError, paystack.PaystackError) as exc:
                errors.append(f"Transaction {transaction_id}: {exc}")
                continue
            if txn.status in {
                Transaction.Status.SUCCESS,
                Transaction.Status.FAILED,
                Transaction.Status.REVERSED,
            }:
                resolved += 1
            else:
                pending_count += 1

        self.stdout.write(
            f"Checked={checked}, resolved={resolved}, still_pending={pending_count}, "
            f"errors={len(errors)}"
        )
        for error in errors:
            self.stderr.write(self.style.WARNING(error))
        if errors:
            raise CommandError(f"{len(errors)} transaction(s) need manual review.")
