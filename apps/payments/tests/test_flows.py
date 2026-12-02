import hashlib
import hmac
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from io import StringIO
from threading import Barrier
from unittest import mock

from django.contrib.admin.sites import AdminSite
from django.core.management import CommandError, call_command
from django.db import IntegrityError, close_old_connections, connection, transaction
from django.test import TestCase, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import PayoutAccount, User
from apps.disputes.admin import DisputeAdmin
from apps.disputes.models import Dispute
from apps.payments import services
from apps.payments.models import LedgerEntry, Transaction, WebhookEvent
from apps.projects.models import Milestone, Project
from apps.projects.services import InvalidTransitionError, transition

SECRET = "sk_test_unit"
S = Milestone.Status


def sign(body):
    return hmac.new(SECRET.encode(), body, hashlib.sha512).hexdigest()


@override_settings(
    PAYSTACK_SECRET_KEY=SECRET, PAYOUT_MODE="simulated", SITE_URL="http://testserver"
)
class EscrowFlowTests(TestCase):
    def setUp(self):
        self.client_user = User.objects.create_user("ama", "ama@x.com", "pw12345!x", role="client")
        self.free = User.objects.create_user("kofi", "kofi@x.com", "pw12345!x", role="freelancer")
        self.payout_account = PayoutAccount.objects.create(
            user=self.free,
            kind="mobile_money",
            bank_code="MTN",
            account_number="0551234987",
            account_name="Kofi Mensah",
        )
        self.project = Project.objects.create(
            client=self.client_user, freelancer=self.free, title="Website"
        )
        self.m = Milestone.objects.create(project=self.project, title="Design", amount=50000)

    def _fund(self):
        with mock.patch(
            "apps.payments.paystack.initialize_transaction",
            return_value={
                "authorization_url": "https://checkout.paystack.com/x",
                "access_code": "ac",
            },
        ):
            services.start_funding(self.m, self.client_user)
        return Transaction.objects.get(kind="funding")

    def _webhook(self, payload):
        body = json.dumps(payload).encode()
        return self.client.post(
            reverse("payments:webhook"),
            body,
            content_type="application/json",
            HTTP_X_PAYSTACK_SIGNATURE=sign(body),
        )

    def _fund_and_dispute(self):
        funding = self._fund()
        services.confirm_funding(
            funding.reference,
            {"status": "success", "amount": self.m.amount, "currency": self.m.project.currency},
        )
        transition(self.m.pk, S.DISPUTED, actor=self.client_user, note="Dispute opened")
        return Dispute.objects.create(
            milestone=self.m, raised_by=self.client_user, reason="Work is disputed"
        )

    def test_full_flow_fund_submit_approve_release(self):
        txn = self._fund()
        self.assertEqual(txn.initiated_by, self.client_user)
        self.assertEqual(txn.paystack_access_code, "ac")
        r = self._webhook(
            {
                "event": "charge.success",
                "data": {
                    "id": 1,
                    "reference": txn.reference,
                    "status": "success",
                    "amount": 50000,
                    "currency": "GHS",
                },
            }
        )
        self.assertEqual(r.status_code, 200)
        self.m.refresh_from_db()
        self.assertEqual(self.m.status, S.FUNDED)
        self.assertEqual(self.m.escrow_balance, 50000)

        transition(self.m.pk, S.SUBMITTED, actor=self.free)
        transition(self.m.pk, S.APPROVED, actor=self.client_user)
        services.release_milestone(self.m.pk)
        self.m.refresh_from_db()
        self.assertEqual(self.m.status, S.RELEASED)
        self.assertEqual(self.m.escrow_balance, 0)
        self.project.refresh_from_db()
        self.assertEqual(self.project.status, Project.Status.COMPLETED)

    def test_duplicate_webhook_credits_escrow_once(self):
        txn = self._fund()
        payload = {
            "event": "charge.success",
            "data": {
                "id": 9,
                "reference": txn.reference,
                "status": "success",
                "amount": 50000,
                "currency": "GHS",
            },
        }
        self._webhook(payload)
        self._webhook(payload)
        services.confirm_funding(txn.reference, payload["data"])  # callback racing the webhook
        self.assertEqual(LedgerEntry.objects.count(), 1)
        self.assertEqual(WebhookEvent.objects.count(), 1)

    def test_only_one_pending_funding_attempt_per_milestone(self):
        txn = self._fund()
        with (
            mock.patch(
                "apps.payments.paystack.verify_transaction",
                return_value={"status": "ongoing", "reference": txn.reference},
            ) as verify,
            mock.patch("apps.payments.paystack.initialize_transaction") as initialize,
            self.assertRaisesMessage(ValueError, "still being processed"),
        ):
            services.start_funding(self.m, self.client_user)
        verify.assert_called_once_with(txn.reference)
        initialize.assert_not_called()
        self.assertEqual(Transaction.objects.filter(kind=Transaction.Kind.FUNDING).count(), 1)

        with self.assertRaises(IntegrityError), transaction.atomic():
            Transaction.objects.create(
                milestone=self.m,
                kind=Transaction.Kind.FUNDING,
                reference="duplicate-pending-funding",
                amount=self.m.amount,
            )

    def test_abandoned_checkout_is_reconciled_before_retry(self):
        previous = self._fund()
        with (
            mock.patch(
                "apps.payments.paystack.verify_transaction",
                return_value={"status": "abandoned", "reference": previous.reference},
            ),
            mock.patch(
                "apps.payments.paystack.initialize_transaction",
                return_value={
                    "authorization_url": "https://checkout.paystack.com/retry",
                    "access_code": "retry-code",
                },
            ),
        ):
            url = services.start_funding(self.m, self.client_user)

        previous.refresh_from_db()
        self.assertEqual(previous.status, Transaction.Status.ABANDONED)
        self.assertEqual(url, "https://checkout.paystack.com/retry")
        self.assertEqual(
            Transaction.objects.filter(
                milestone=self.m, kind=Transaction.Kind.FUNDING, status=Transaction.Status.PENDING
            ).count(),
            1,
        )

    def test_retrying_funded_checkout_confirms_payment_without_new_checkout(self):
        txn = self._fund()
        with (
            mock.patch(
                "apps.payments.paystack.verify_transaction",
                return_value={
                    "status": "success",
                    "reference": txn.reference,
                    "amount": txn.amount,
                    "currency": txn.currency,
                },
            ),
            mock.patch("apps.payments.paystack.initialize_transaction") as initialize,
        ):
            url = services.start_funding(self.m, self.client_user)

        self.assertIsNone(url)
        initialize.assert_not_called()
        txn.refresh_from_db()
        self.m.refresh_from_db()
        self.assertEqual(txn.status, Transaction.Status.SUCCESS)
        self.assertEqual(self.m.status, S.FUNDED)
        self.assertEqual(self.m.escrow_balance, self.m.amount)

    def test_stale_pending_funding_reconciliation_keeps_unresolved_payment_pending(self):
        txn = self._fund()
        Transaction.objects.filter(pk=txn.pk).update(created_at=timezone.now() - timedelta(hours=2))
        output = StringIO()
        with mock.patch(
            "apps.payments.paystack.verify_transaction",
            return_value={"status": "ongoing", "reference": txn.reference},
        ) as verify:
            call_command("reconcile_pending_funding", stdout=output)

        txn.refresh_from_db()
        self.assertEqual(txn.status, Transaction.Status.PENDING)
        verify.assert_called_once_with(txn.reference)
        self.assertIn("still_pending=1", output.getvalue())

    def test_stale_pending_funding_reconciliation_keeps_provider_errors_pending(self):
        txn = self._fund()
        Transaction.objects.filter(pk=txn.pk).update(created_at=timezone.now() - timedelta(hours=2))
        output = StringIO()
        error_output = StringIO()
        with (
            mock.patch(
                "apps.payments.paystack.verify_transaction",
                side_effect=services.paystack.PaystackError("Paystack unavailable"),
            ),
            self.assertRaisesMessage(
                CommandError, "Could not verify 1 pending funding transaction"
            ),
        ):
            call_command(
                "reconcile_pending_funding",
                stdout=output,
                stderr=error_output,
            )

        txn.refresh_from_db()
        self.assertEqual(txn.status, Transaction.Status.PENDING)
        self.assertIn("errors=1", output.getvalue())
        self.assertIn("verification failed", error_output.getvalue())

    def test_charge_failed_webhook_releases_funding_retry(self):
        txn = self._fund()
        response = self._webhook(
            {
                "event": "charge.failed",
                "data": {"reference": txn.reference, "status": "failed"},
            }
        )
        txn.refresh_from_db()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(txn.status, Transaction.Status.FAILED)
        self.assertEqual(self.m.status, S.PENDING_FUNDING)

    def test_failed_checkout_initialization_allows_funding_retry(self):
        with (
            mock.patch(
                "apps.payments.paystack.initialize_transaction",
                side_effect=services.paystack.PaystackError("Paystack unavailable"),
            ),
            self.assertRaises(services.paystack.PaystackError),
        ):
            services.start_funding(self.m, self.client_user)

        failed_txn = Transaction.objects.get(kind=Transaction.Kind.FUNDING)
        self.assertEqual(failed_txn.status, Transaction.Status.FAILED)
        self.assertEqual(failed_txn.gateway_response, {"error": "Paystack unavailable"})

        with mock.patch(
            "apps.payments.paystack.initialize_transaction",
            return_value={
                "authorization_url": "https://checkout.paystack.com/retry",
                "access_code": "retry-code",
            },
        ):
            url = services.start_funding(self.m, self.client_user)

        self.assertEqual(url, "https://checkout.paystack.com/retry")
        self.assertEqual(Transaction.objects.filter(kind=Transaction.Kind.FUNDING).count(), 2)

    def test_database_rejects_nonpositive_money_and_invalid_ledger_signs(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            Milestone.objects.create(
                project=self.project,
                title="Zero amount",
                amount=0,
            )

        with self.assertRaises(IntegrityError), transaction.atomic():
            Transaction.objects.create(
                milestone=self.m,
                kind=Transaction.Kind.FUNDING,
                reference="zero-amount",
                amount=0,
            )

        for index, (entry_type, amount) in enumerate(
            [
                (LedgerEntry.EntryType.ESCROW_IN, -1),
                (LedgerEntry.EntryType.PAYOUT, 1),
                (LedgerEntry.EntryType.REFUND, 1),
                (LedgerEntry.EntryType.ESCROW_IN, 0),
            ]
        ):
            txn = Transaction.objects.create(
                milestone=self.m,
                kind=Transaction.Kind.FUNDING,
                status=Transaction.Status.FAILED,
                reference=f"invalid-ledger-{index}",
                amount=1,
            )
            with self.assertRaises(IntegrityError), transaction.atomic():
                LedgerEntry.objects.create(
                    milestone=self.m,
                    transaction=txn,
                    entry_type=entry_type,
                    amount=amount,
                )

    def test_bad_signature_rejected(self):
        r = self.client.post(
            reverse("payments:webhook"),
            b'{"event":"charge.success","data":{}}',
            content_type="application/json",
            HTTP_X_PAYSTACK_SIGNATURE="nope",
        )
        self.assertEqual(r.status_code, 403)
        self.assertEqual(WebhookEvent.objects.count(), 0)

    def test_underpayment_does_not_fund(self):
        txn = self._fund()
        services.confirm_funding(
            txn.reference, {"status": "success", "amount": 100, "currency": "GHS"}
        )
        txn.refresh_from_db()
        self.m.refresh_from_db()
        self.assertEqual(txn.status, Transaction.Status.PENDING)
        self.assertEqual(self.m.status, S.PENDING_FUNDING)
        self.assertEqual(LedgerEntry.objects.count(), 0)
        with (
            mock.patch(
                "apps.payments.paystack.verify_transaction",
                return_value={
                    "status": "success",
                    "reference": txn.reference,
                    "amount": 100,
                    "currency": "GHS",
                },
            ),
            mock.patch("apps.payments.paystack.initialize_transaction") as initialize,
            self.assertRaisesMessage(ValueError, "still being processed"),
        ):
            services.start_funding(self.m, self.client_user)
        initialize.assert_not_called()

    def test_cannot_skip_states(self):
        with self.assertRaises(InvalidTransitionError):
            transition(self.m.pk, S.RELEASED)

    @override_settings(PAYOUT_MODE="paystack")
    def test_failed_transfer_returns_to_approved(self):
        txn = self._fund()
        services.confirm_funding(
            txn.reference, {"status": "success", "amount": 50000, "currency": "GHS"}
        )
        transition(self.m.pk, S.SUBMITTED)
        transition(self.m.pk, S.APPROVED)
        self.payout_account.paystack_recipient_code = "RCP_test"
        self.payout_account.save(update_fields=["paystack_recipient_code"])
        with mock.patch(
            "apps.payments.paystack.initiate_transfer",
            return_value={"transfer_code": "TRF_1", "id": 5, "status": "pending"},
        ):
            payout = services.release_milestone(self.m.pk, actor=self.client_user)
        self.assertEqual(payout.initiated_by, self.client_user)
        self.assertEqual(payout.payout_account, self.payout_account)
        self.assertEqual(payout.payout_recipient_code, "RCP_test")
        self.assertEqual(payout.paystack_transfer_code, "TRF_1")
        self._webhook(
            {
                "event": "transfer.failed",
                "data": {"id": 5, "reference": payout.reference, "status": "failed"},
            }
        )
        self.m.refresh_from_db()
        self.assertEqual(self.m.status, S.APPROVED)
        self.assertEqual(self.m.escrow_balance, 50000)  # money still held, retry possible

    def test_dispute_then_refund(self):
        txn = self._fund()
        services.confirm_funding(
            txn.reference, {"status": "success", "amount": 50000, "currency": "GHS"}
        )
        self.client.force_login(self.client_user)
        self.client.post(reverse("disputes:raise", args=[self.m.pk]), {"reason": "Not delivered"})
        self.m.refresh_from_db()
        self.assertEqual(self.m.status, S.DISPUTED)
        refund = services.refund_milestone(self.m.pk, actor=self.client_user)
        self.assertEqual(refund.initiated_by, self.client_user)
        self.m.refresh_from_db()
        self.assertEqual(self.m.status, S.REFUNDED)
        self.assertEqual(self.m.escrow_balance, 0)

    @override_settings(PAYOUT_MODE="paystack")
    def test_dispute_release_stays_pending_until_transfer_and_reopens_on_reversal(self):
        dispute = self._fund_and_dispute()
        self.payout_account.paystack_recipient_code = "RCP_dispute"
        self.payout_account.save(update_fields=["paystack_recipient_code"])
        staff = User.objects.create_user("staff", "staff@example.com", "pw12345!x", is_staff=True)
        self.client.force_login(staff)

        with mock.patch(
            "apps.payments.paystack.initiate_transfer",
            return_value={"transfer_code": "TRF_dispute", "id": 701, "status": "pending"},
        ):
            response = self.client.post(
                reverse("disputes:resolve", args=[dispute.pk, "release"]), {"note": "Release"}
            )

        self.assertEqual(response.status_code, 302)
        dispute.refresh_from_db()
        self.m.refresh_from_db()
        self.assertEqual(dispute.status, Dispute.Status.PENDING_RELEASE)
        self.assertIsNone(dispute.resolved_at)
        self.assertEqual(self.m.status, S.RELEASING)
        first_payout = Transaction.objects.get(kind=Transaction.Kind.PAYOUT)

        self._webhook(
            {
                "event": "transfer.failed",
                "data": {"id": 701, "reference": first_payout.reference, "status": "failed"},
            }
        )
        dispute.refresh_from_db()
        self.m.refresh_from_db()
        self.assertEqual(dispute.status, Dispute.Status.PENDING_RELEASE)
        self.assertIsNone(dispute.resolved_at)
        self.assertEqual(self.m.status, S.APPROVED)

        with mock.patch(
            "apps.payments.paystack.initiate_transfer",
            return_value={"transfer_code": "TRF_retry", "id": 704, "status": "pending"},
        ):
            payout = services.release_milestone(self.m.pk, actor=staff)

        self._webhook(
            {
                "event": "transfer.success",
                "data": {"id": 704, "reference": payout.reference, "status": "success"},
            }
        )
        dispute.refresh_from_db()
        self.m.refresh_from_db()
        self.assertEqual(dispute.status, Dispute.Status.RESOLVED_RELEASE)
        self.assertIsNotNone(dispute.resolved_at)
        self.assertEqual(self.m.status, S.RELEASED)

        self._webhook(
            {
                "event": "transfer.reversed",
                "data": {"id": 704, "reference": payout.reference, "status": "reversed"},
            }
        )
        dispute.refresh_from_db()
        self.m.refresh_from_db()
        payout.refresh_from_db()
        self.assertEqual(payout.status, Transaction.Status.REVERSED)
        self.assertEqual(self.m.status, S.APPROVED)
        self.assertIsNone(self.m.released_at)
        self.assertEqual(self.m.escrow_balance, self.m.amount)
        self.assertEqual(dispute.status, Dispute.Status.PENDING_RELEASE)
        self.assertIsNone(dispute.resolved_at)

    @override_settings(PAYOUT_MODE="paystack")
    def test_refund_request_error_stays_pending_for_manual_review(self):
        dispute = self._fund_and_dispute()
        staff = User.objects.create_user(
            "review-staff", "review-staff@example.com", "pw12345!x", is_staff=True
        )
        self.client.force_login(staff)
        with mock.patch(
            "apps.payments.paystack.create_refund",
            side_effect=services.paystack.PaystackError("Paystack unavailable"),
        ):
            response = self.client.post(
                reverse("disputes:resolve", args=[dispute.pk, "refund"]),
                {"note": "Refund pending review"},
            )

        self.assertEqual(response.status_code, 302)
        dispute.refresh_from_db()
        refund = Transaction.objects.get(kind=Transaction.Kind.REFUND)
        self.assertEqual(dispute.status, Dispute.Status.PENDING_REFUND)
        self.assertEqual(refund.status, Transaction.Status.PENDING)
        self.assertEqual(refund.gateway_response, {"error": "Paystack unavailable"})
        with self.assertRaisesMessage(ValueError, "already being processed"):
            services.refund_milestone(self.m.pk, actor=staff)

    @override_settings(PAYOUT_MODE="paystack")
    def test_failed_dispute_refund_can_be_reviewed_retried_and_confirmed(self):
        dispute = self._fund_and_dispute()
        staff = User.objects.create_user(
            "refund-staff", "refund-staff@example.com", "pw12345!x", is_staff=True
        )
        self.client.force_login(staff)

        with mock.patch(
            "apps.payments.paystack.create_refund",
            return_value={"id": 702, "status": "pending"},
        ):
            response = self.client.post(
                reverse("disputes:resolve", args=[dispute.pk, "refund"]), {"note": "Refund"}
            )
        self.assertEqual(response.status_code, 302)
        dispute.refresh_from_db()
        self.m.refresh_from_db()
        self.assertEqual(dispute.status, Dispute.Status.PENDING_REFUND)
        self.assertIsNone(dispute.resolved_at)
        self.assertEqual(self.m.status, S.DISPUTED)
        with self.assertRaisesMessage(ValueError, "already being processed"):
            services.refund_milestone(self.m.pk, actor=staff)
        with self.assertRaises(IntegrityError), transaction.atomic():
            Transaction.objects.create(
                milestone=self.m,
                kind=Transaction.Kind.REFUND,
                reference="duplicate-pending-refund",
                amount=self.m.amount,
            )

        self._webhook({"event": "refund.failed", "data": {"id": 702, "status": "failed"}})
        dispute.refresh_from_db()
        self.assertEqual(dispute.status, Dispute.Status.REFUND_FAILED)
        self.assertIsNone(dispute.resolved_at)

        model_admin = DisputeAdmin(Dispute, AdminSite())
        request = mock.Mock(user=staff)
        with (
            mock.patch.object(model_admin, "message_user"),
            mock.patch(
                "apps.payments.paystack.create_refund",
                return_value={"id": 703, "status": "pending"},
            ),
        ):
            model_admin.retry_failed_refunds(request, Dispute.objects.filter(pk=dispute.pk))

        dispute.refresh_from_db()
        self.assertEqual(dispute.status, Dispute.Status.PENDING_REFUND)
        retry = Transaction.objects.get(paystack_id="703")
        self._webhook(
            {
                "event": "refund.processed",
                "data": {"id": 703, "status": "processed"},
            }
        )

        dispute.refresh_from_db()
        self.m.refresh_from_db()
        retry.refresh_from_db()
        self.assertEqual(retry.status, Transaction.Status.SUCCESS)
        self.assertEqual(dispute.status, Dispute.Status.RESOLVED_REFUND)
        self.assertIsNotNone(dispute.resolved_at)
        self.assertEqual(self.m.status, S.REFUNDED)
        self.assertEqual(self.m.escrow_balance, 0)

    def test_payout_rejects_mismatched_account_currency(self):
        txn = self._fund()
        services.confirm_funding(
            txn.reference, {"status": "success", "amount": 50000, "currency": "GHS"}
        )
        transition(self.m.pk, S.SUBMITTED)
        transition(self.m.pk, S.APPROVED)
        self.payout_account.currency = "NGN"
        self.payout_account.save(update_fields=["currency"])

        with self.assertRaisesMessage(ValueError, "currency does not match"):
            services.release_milestone(self.m.pk)

        self.m.refresh_from_db()
        self.assertEqual(self.m.status, S.APPROVED)
        self.assertFalse(Transaction.objects.filter(kind=Transaction.Kind.PAYOUT).exists())

    def test_paystack_recipient_code_is_unique_but_blank_codes_are_allowed(self):
        self.payout_account.paystack_recipient_code = "RCP_unique"
        self.payout_account.save(update_fields=["paystack_recipient_code"])

        with self.assertRaises(IntegrityError), transaction.atomic():
            other_user = User.objects.create_user("other", "other@example.com", "password")
            PayoutAccount.objects.create(
                user=other_user,
                kind=PayoutAccount.Kind.MOBILE_MONEY,
                bank_code="MTN",
                account_number="0550000000",
                account_name="Other Freelancer",
                paystack_recipient_code="RCP_unique",
            )

        other_user = User.objects.create_user("another", "another@example.com", "password")
        PayoutAccount.objects.create(
            user=other_user,
            kind=PayoutAccount.Kind.MOBILE_MONEY,
            bank_code="MTN",
            account_number="0550000001",
            account_name="Another Freelancer",
        )

    def test_other_users_cannot_view_project(self):
        stranger = User.objects.create_user("x", "x@x.com", "pw12345!x")
        self.client.force_login(stranger)
        self.assertEqual(self.client.get(self.project.get_absolute_url()).status_code, 403)


class FundingConcurrencyTests(TransactionTestCase):
    def setUp(self):
        self.client_user = User.objects.create_user(
            "concurrent-client", "concurrent@example.com", "pw12345!x", role="client"
        )
        project = Project.objects.create(client=self.client_user, title="Concurrent funding")
        self.milestone = Milestone.objects.create(project=project, title="Work", amount=10000)

    def test_concurrent_funding_attempts_create_one_pending_transaction(self):
        if connection.vendor != "postgresql":
            self.skipTest("Row-lock concurrency is validated on PostgreSQL in CI")

        barrier = Barrier(2)

        def start_funding():
            close_old_connections()
            try:
                milestone = Milestone.objects.get(pk=self.milestone.pk)
                client = User.objects.get(pk=self.client_user.pk)
                barrier.wait(timeout=10)
                try:
                    url = services.start_funding(milestone, client)
                    return "started", url
                except ValueError as exc:
                    return "rejected", str(exc)
            finally:
                close_old_connections()

        with (
            mock.patch(
                "apps.payments.paystack.initialize_transaction",
                return_value={
                    "authorization_url": "https://checkout.paystack.com/concurrent",
                    "access_code": "concurrent-code",
                },
            ) as initialize,
            ThreadPoolExecutor(max_workers=2) as executor,
        ):
            results = list(executor.map(lambda _: start_funding(), range(2)))

        self.assertEqual(sum(result[0] == "started" for result in results), 1)
        self.assertEqual(sum(result[0] == "rejected" for result in results), 1)
        self.assertEqual(initialize.call_count, 1)
        self.assertEqual(
            Transaction.objects.filter(
                milestone=self.milestone,
                kind=Transaction.Kind.FUNDING,
                status=Transaction.Status.PENDING,
            ).count(),
            1,
        )
