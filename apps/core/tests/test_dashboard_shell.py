from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.payments.models import Transaction
from apps.projects.models import Milestone, Project


@override_settings(
    STORAGES={
        "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
        "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
    }
)
class DashboardShellTests(TestCase):
    def setUp(self):
        self.client_user = User.objects.create_user(
            username="workspace-client",
            email="client@example.com",
            password="Correct-Horse-Battery-1",
        )
        self.freelancer = User.objects.create_user(
            username="workspace-freelancer",
            email="freelancer@example.com",
            password="Correct-Horse-Battery-1",
            role=User.Role.FREELANCER,
        )
        self.project = Project.objects.create(
            client=self.client_user,
            freelancer=self.freelancer,
            title="Workspace design",
        )
        self.milestone = Milestone.objects.create(
            project=self.project,
            title="First draft",
            amount=25000,
        )
        self.client.force_login(self.client_user)

    def test_dashboard_uses_app_shell_without_public_footer(self):
        response = self.client.get(reverse("dashboard"))

        self.assertContains(response, 'id="app-sidebar"')
        self.assertContains(response, 'aria-label="Open account menu"')
        self.assertContains(response, 'aria-label="Notifications"')
        self.assertContains(response, "profile-avatar.svg")
        self.assertContains(response, 'action="/logout/"')
        self.assertNotContains(response, 'id="footer"')
        self.assertNotContains(response, 'href="/payout-account/"')

    def test_freelancer_payout_page_is_listed_under_account(self):
        self.client.force_login(self.freelancer)

        response = self.client.get(reverse("payout_account"))
        html = response.content.decode()

        self.assertContains(response, "Where should we pay you?")
        self.assertContains(response, 'aria-current="page"')
        self.assertLess(html.index(">Account</p>"), html.index('href="/payout-account/"'))
        self.assertNotContains(response, 'id="footer"')

    def test_action_notification_links_to_project(self):
        self.milestone.status = Milestone.Status.SUBMITTED
        self.milestone.submitted_at = timezone.now()
        self.milestone.save(update_fields=["status", "submitted_at"])

        response = self.client.get(reverse("dashboard"))

        self.assertContains(response, 'aria-label="Notifications (1)"')
        self.assertContains(response, "Review submitted work")
        self.assertContains(response, self.project.get_absolute_url())

    def test_transactions_page_shows_only_transactions_for_the_signed_in_users_projects(self):
        Transaction.objects.create(
            milestone=self.milestone,
            kind=Transaction.Kind.FUNDING,
            reference="own-transaction",
            amount=25000,
        )
        other_client = User.objects.create_user(
            username="other-client",
            email="other@example.com",
            password="Correct-Horse-Battery-1",
        )
        other_project = Project.objects.create(client=other_client, title="Private project")
        other_milestone = Milestone.objects.create(
            project=other_project,
            title="Private milestone",
            amount=50000,
        )
        Transaction.objects.create(
            milestone=other_milestone,
            kind=Transaction.Kind.FUNDING,
            reference="other-transaction",
            amount=50000,
        )

        response = self.client.get(reverse("transactions"))

        self.assertContains(response, "own-transaction")
        self.assertNotContains(response, "other-transaction")
        self.assertContains(response, 'id="transaction-history-table"')
        self.assertContains(response, 'data-datatable')
        self.assertContains(response, "vendor/dataTables.min.js")

    def test_dashboard_transactions_link_to_full_history(self):
        response = self.client.get(reverse("dashboard"))

        self.assertContains(response, reverse("transactions"))
        self.assertContains(response, 'id="recent-transactions-table"')
        self.assertContains(response, "vendor/dataTables.min.js")
