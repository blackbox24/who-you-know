from django.core.management.base import BaseCommand, CommandError

from apps.core.notifications import dispatch_due_emails, schedule_lifecycle_notices


class Command(BaseCommand):
    help = "Queue lifecycle notices and deliver pending email notifications."

    def handle(self, *args, **options):
        queued = schedule_lifecycle_notices()
        sent, failed = dispatch_due_emails()
        self.stdout.write(f"Queued={queued}, sent={sent}, failed={failed}")
        if failed:
            raise CommandError(f"{failed} email(s) failed; inspect the email outbox.")
