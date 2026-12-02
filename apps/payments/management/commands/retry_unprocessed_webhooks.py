from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from apps.payments.models import WebhookEvent
from apps.payments.webhooks import process_webhook_event


class Command(BaseCommand):
    help = "Retry due, unprocessed Paystack webhook events."

    def handle(self, *args, **options):
        event_ids = (
            WebhookEvent.objects.filter(
                processed_at__isnull=True,
                next_attempt_at__lte=timezone.now(),
            )
            .order_by("received_at")
            .values_list("pk", flat=True)
        )
        processed = 0
        failed = 0
        for event_id in event_ids.iterator():
            if process_webhook_event(event_id):
                processed += 1
            else:
                failed += 1

        self.stdout.write(f"Processed={processed}, still_failing={failed}")
        if failed:
            raise CommandError(f"{failed} webhook event(s) still fail processing.")
