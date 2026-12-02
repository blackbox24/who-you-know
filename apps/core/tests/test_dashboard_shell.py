from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import PayoutAccount, User
from apps.core.models import AppNotificationRead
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
        self.assertEqual(response.content.count(reverse("projects:create").encode()), 1)
        self.assertContains(response, reverse("projects:list"))
        self.assertContains(response, 'class="app-shell flex h-screen min-h-0 overflow-hidden')
        self.assertContains(
            response,
            'id="app-scroll-region" class="min-h-0 flex-1 overflow-y-auto overscroll-contain"',
        )
        self.assertContains(response, 'class="relative z-20 shrink-0 border-b')
        self.assertContains(
            response,
            'aria-label="Workspace navigation" class="min-h-0 flex-1 overflow-y-auto overscroll-contain',
        )
        self.assertNotContains(response, 'id="footer"')
        self.assertNotContains(response, 'href="/payout-account/"')

    def test_freelancer_payout_page_is_listed_under_account(self):
        self.client.force_login(self.freelancer)

        response = self.client.get(reverse("payout_account"))
        html = response.content.decode()

        self.assertContains(response, "Payout account")
        self.assertContains(response, "No payout account added yet")
        self.assertContains(response, "Save as default payout account")
        self.assertContains(response, 'aria-current="page"')
        self.assertLess(html.index(">Account</p>"), html.index('href="/payout-account/"'))
        self.assertNotContains(response, 'id="footer"')

    def test_payout_page_masks_the_active_account_number(self):
        PayoutAccount.objects.create(
            user=self.freelancer,
            kind=PayoutAccount.Kind.MOBILE_MONEY,
            bank_code="VOD",
            bank_name="Telecel Cash",
            account_number="0241234567",
            account_name="Ama Kwarteng",
        )
        self.client.force_login(self.freelancer)

        response = self.client.get(reverse("payout_account"))

        self.assertContains(response, "Ama Kwarteng")
        self.assertContains(response, "Telecel Cash")
        self.assertContains(response, "•••• 4567")
        self.assertNotContains(response, "0241234567")

    def test_action_notification_links_to_project(self):
        self.milestone.status = Milestone.Status.SUBMITTED
        self.milestone.submitted_at = timezone.now()
        self.milestone.save(update_fields=["status", "submitted_at"])

        response = self.client.get(reverse("dashboard"))

        self.assertContains(response, 'aria-label="Notifications (1)"')
        self.assertContains(response, "Review submitted work")
        self.assertContains(response, self.project.get_absolute_url())
        self.assertContains(response, 'class="bg-emerald-50/70 transition-colors"')

    def test_opening_notification_marks_it_read_and_user_can_mark_it_unread(self):
        self.milestone.status = Milestone.Status.SUBMITTED
        self.milestone.submitted_at = timezone.now()
        self.milestone.save(update_fields=["status", "submitted_at"])
        notification = self.client.get(reverse("dashboard")).context["app_notifications"][0]

        response = self.client.post(
            reverse("notification_mark"),
            {"notification_key": notification["key"], "action": "open"},
        )

        self.assertRedirects(
            response,
            self.project.get_absolute_url(),
            fetch_redirect_response=False,
        )
        self.assertTrue(
            AppNotificationRead.objects.filter(
                user=self.client_user,
                notification_key=notification["key"],
            ).exists()
        )
        read_response = self.client.get(reverse("dashboard"))
        self.assertTrue(read_response.context["app_notifications"][0]["is_read"])
        self.assertContains(read_response, 'class="bg-white transition-colors"')
        self.assertContains(read_response, "Mark unread")

        response = self.client.post(
            reverse("notification_mark"),
            {
                "notification_key": notification["key"],
                "action": "unread",
                "next": reverse("dashboard"),
            },
        )

        self.assertRedirects(response, reverse("dashboard"))
        unread_response = self.client.get(reverse("dashboard"))
        self.assertFalse(unread_response.context["app_notifications"][0]["is_read"])
        self.assertContains(unread_response, 'class="bg-emerald-50/70 transition-colors"')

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
        self.assertContains(response, "data-datatable")
        self.assertContains(response, "vendor/dataTables.min.js")

    def test_dashboard_transactions_link_to_full_history(self):
        response = self.client.get(reverse("dashboard"))

        self.assertContains(response, reverse("transactions"))
        self.assertContains(response, 'id="recent-transactions-table"')
        self.assertContains(response, "vendor/dataTables.min.js")

    @override_settings(CLIENT_FEE_SCHEDULE={"GHS": (100, 25, 0)})
    def test_sidebar_marks_project_section_and_create_page_as_current(self):
        project_response = self.client.get(self.project.get_absolute_url())
        self.assertContains(project_response, 'href="/projects/"')
        self.assertContains(project_response, 'aria-current="page"')
        self.assertContains(project_response, "bg-emerald-50 text-emerald-800")

        create_response = self.client.get(reverse("projects:create"))
        self.assertContains(create_response, 'href="/projects/new/"')
        self.assertContains(create_response, 'aria-current="page"')
        self.assertContains(create_response, "bg-emerald-50 text-emerald-800")
