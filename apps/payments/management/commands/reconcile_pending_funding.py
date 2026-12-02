from datetime import timedelta

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from apps.payments import paystack, services
from apps.payments.models import Transaction


class Command(BaseCommand):
    help = "Verify pending Paystack funding transactions older than one hour."

    def add_arguments(self, parser):
        parser.add_argument(
            "--older-than-minutes",
            type=int,
            default=60,
            help="Only verify pending funding transactions at least this old (default: 60).",
        )

    def handle(self, *args, **options):
        older_than_minutes = options["older_than_minutes"]
        if older_than_minutes < 1:
            raise CommandError("--older-than-minutes must be at least 1.")

        cutoff = timezone.now() - timedelta(minutes=older_than_minutes)
        pending = Transaction.objects.filter(
            kind=Transaction.Kind.FUNDING,
            status=Transaction.Status.PENDING,
            created_at__lte=cutoff,
        )
        checked = 0
        succeeded = 0
        failed = 0
        abandoned = 0
        still_pending = 0
        errors = 0

        for txn in pending.iterator():
            checked += 1
            try:
                updated_txn = services.confirm_funding(txn.reference)
            except paystack.PaystackError as exc:
                errors += 1
                self.stderr.write(
                    self.style.WARNING(f"{txn.reference}: verification failed: {exc}")
                )
                continue

            if updated_txn.status == Transaction.Status.SUCCESS:
                succeeded += 1
            elif updated_txn.status == Transaction.Status.FAILED:
                failed += 1
            elif updated_txn.status == Transaction.Status.ABANDONED:
                abandoned += 1
            else:
                still_pending += 1

        self.stdout.write(
            f"Checked {checked}: succeeded={succeeded}, failed={failed}, "
            f"abandoned={abandoned}, still_pending={still_pending}, errors={errors}"
        )
        if errors:
            raise CommandError(f"Could not verify {errors} pending funding transaction(s).")
