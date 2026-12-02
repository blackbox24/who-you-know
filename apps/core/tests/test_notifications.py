from datetime import timedelta

from django.core import mail
from django.test import TestCase, override_settings
from django.utils import timezone

from apps.accounts.models import User
from apps.core.models import EmailOutbox
from apps.core.notifications import dispatch_due_emails, schedule_lifecycle_notices
from apps.disputes.models import Dispute
from apps.projects.models import Milestone, Project


@override_settings(
    DEFAULT_FROM_EMAIL="VaultPay <notices@example.com>",
    OPS_EMAIL="ops@example.com",
    PAYOUT_MODE="simulated",
    SITE_URL="https://vaultpay.example",
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
)
class LifecycleNotificationTests(TestCase):
    def setUp(self):
        self.client_user = User.objects.create_user(
            "client", "client@example.com", "pw12345!x", role=User.Role.CLIENT
        )
        self.freelancer = User.objects.create_user(
            "freelancer", "freelancer@example.com", "pw12345!x", role=User.Role.FREELANCER
        )
        self.project = Project.objects.create(
            client=self.client_user, freelancer=self.freelancer, title="Website"
        )
        self.milestone = Milestone.objects.create(
            project=self.project, title="Design", amount=10000
        )

    def test_overdue_funded_milestone_notices_escalate_idempotently(self):
        now = timezone.now()
        self.milestone.status = Milestone.Status.FUNDED
        self.milestone.funded_at = now - timedelta(days=20)
        self.milestone.due_date = timezone.localdate() - timedelta(days=10)
        self.milestone.save(update_fields=["status", "funded_at", "due_date"])

        queued = schedule_lifecycle_notices(now)
        second_run = schedule_lifecycle_notices(now)

        self.assertEqual(queued, 5)
        self.assertEqual(second_run, 0)
        self.assertEqual(EmailOutbox.objects.count(), 5)
        self.assertEqual(
            EmailOutbox.objects.filter(kind="funded-inactivity-escalation").count(), 1
        )
        self.assertEqual(self.milestone.escrow_balance, 0)
        self.assertEqual(self.milestone.status, Milestone.Status.FUNDED)

    def test_unreviewed_submission_notifies_client_and_escalates_without_release(self):
        now = timezone.now()
        self.milestone.status = Milestone.Status.SUBMITTED
        self.milestone.submitted_at = now - timedelta(days=8)
        self.milestone.save(update_fields=["status", "submitted_at"])

        schedule_lifecycle_notices(now)

        self.assertEqual(EmailOutbox.objects.count(), 3)
        self.assertTrue(
            EmailOutbox.objects.filter(kind="submission-review-escalation").exists()
        )
        self.assertEqual(self.milestone.status, Milestone.Status.SUBMITTED)
        self.assertEqual(self.milestone.escrow_balance, 0)

    def test_stale_dispute_notifies_counterparty_and_ops_without_resolving(self):
        self.milestone.status = Milestone.Status.DISPUTED
        self.milestone.save(update_fields=["status"])
        dispute = Dispute.objects.create(
            milestone=self.milestone,
            raised_by=self.client_user,
            reason="Work is incomplete",
        )
        Dispute.objects.filter(pk=dispute.pk).update(
            created_at=timezone.now() - timedelta(days=8)
        )

        schedule_lifecycle_notices()

        dispute.refresh_from_db()
        self.assertEqual(dispute.status, Dispute.Status.OPEN)
        self.assertEqual(EmailOutbox.objects.count(), 4)
        self.assertTrue(
            EmailOutbox.objects.filter(kind="dispute-response-escalation-1").exists()
        )
        self.assertEqual(self.milestone.status, Milestone.Status.DISPUTED)

    def test_email_delivery_marks_success_and_retries_failure(self):
        message = EmailOutbox.objects.create(
            dedupe_key="email-success",
            kind="test",
            recipient="client@example.com",
            subject="Notice",
            body="Body",
        )

        sent, failed = dispatch_due_emails()

        message.refresh_from_db()
        self.assertEqual((sent, failed), (1, 0))
        self.assertEqual(message.status, EmailOutbox.Status.SENT)
        self.assertEqual(len(mail.outbox), 1)

        retry = EmailOutbox.objects.create(
            dedupe_key="email-retry",
            kind="test",
            recipient="client@example.com",
            subject="Notice",
            body="Body",
        )
        with override_settings(EMAIL_BACKEND="apps.core.tests.test_notifications.FailingEmailBackend"):
            sent, failed = dispatch_due_emails()

        retry.refresh_from_db()
        self.assertEqual((sent, failed), (0, 1))
        self.assertEqual(retry.status, EmailOutbox.Status.PENDING)
        self.assertEqual(retry.attempts, 1)


class FailingEmailBackend:
    def __init__(self, *args, **kwargs):
        pass

    def send_messages(self, email_messages):
        raise RuntimeError("SMTP unavailable")
