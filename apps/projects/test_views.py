from unittest import mock

from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.payments.models import LedgerEntry, Transaction
from apps.projects.models import ActivityLog, Milestone, Project


@override_settings(
    CLIENT_FEE_SCHEDULE={"GHS": (100, 25, 0)},
    STORAGES={
        "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
        "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
    },
)
class ProjectDetailTests(TestCase):
    def setUp(self):
        self.client_user = User.objects.create_user(
            username="client",
            email="client@example.com",
            password="test-password",
            role=User.Role.CLIENT,
        )
        self.project = Project.objects.create(client=self.client_user, title="Portfolio site")
        self.milestone = Milestone.objects.create(
            project=self.project,
            title="Design",
            amount=10000,
        )
        self.client.force_login(self.client_user)

    def test_project_detail_shows_summary_and_available_close_action(self):
        response = self.client.get(self.project.get_absolute_url())

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Project value")
        self.assertContains(response, "Milestones")
        self.assertContains(response, "Cancel project")

    def test_project_detail_hides_close_action_after_funding(self):
        self.milestone.status = Milestone.Status.FUNDED
        self.milestone.save(update_fields=["status"])

        response = self.client.get(self.project.get_absolute_url())

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "Cancel project")
        self.assertContains(response, "Closing is locked while payment, work, or dispute history")
        self.assertContains(response, '<textarea name="reason"')
        self.assertContains(response, "resize-y")


@override_settings(
    STORAGES={
        "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
        "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
    }
)
class ProjectCreateViewTests(TestCase):
    def setUp(self):
        self.client_user = User.objects.create_user(
            username="client",
            email="client@example.com",
            password="test-password",
            role=User.Role.CLIENT,
        )
        self.client.force_login(self.client_user)

    def test_create_page_starts_with_one_milestone_and_allows_adding_more(self):
        response = self.client.get(reverse("projects:create"))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["formset"].total_form_count(), 1)
        self.assertContains(response, "Create a project")
        self.assertContains(response, "Add another milestone")
        self.assertContains(response, "Create project")

    def test_create_saves_project_with_one_required_milestone(self):
        response = self.client.post(
            reverse("projects:create"),
            {
                "title": "Identity design",
                "description": "Create a brand identity.",
                "milestones-TOTAL_FORMS": "1",
                "milestones-INITIAL_FORMS": "0",
                "milestones-MIN_NUM_FORMS": "1",
                "milestones-MAX_NUM_FORMS": "1000",
                "milestones-0-title": "Logo concepts",
                "milestones-0-description": "Present three concepts.",
                "milestones-0-due_date": "",
                "milestones-0-amount_major": "125.00",
            },
        )

        project = Project.objects.get(title="Identity design")
        milestone = project.milestones.get()
        self.assertRedirects(
            response,
            project.get_absolute_url(),
            fetch_redirect_response=False,
        )
        self.assertEqual(milestone.amount, 12500)


@override_settings(
    STORAGES={
        "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
        "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
    }
)
class ProjectListViewTests(TestCase):
    def setUp(self):
        self.client_user = User.objects.create_user(
            username="list-client",
            email="list-client@example.com",
            password="test-password",
            role=User.Role.CLIENT,
        )
        self.freelancer = User.objects.create_user(
            username="list-freelancer",
            email="list-freelancer@example.com",
            password="test-password",
            role=User.Role.FREELANCER,
        )
        self.project = Project.objects.create(
            client=self.client_user,
            freelancer=self.freelancer,
            title="Brand refresh",
            status=Project.Status.ACTIVE,
        )
        Milestone.objects.create(project=self.project, title="Logo", amount=9000)
        other_client = User.objects.create_user(
            username="other-list-client",
            email="other-list-client@example.com",
            password="test-password",
            role=User.Role.CLIENT,
        )
        Project.objects.create(client=other_client, title="Private project")

    def test_client_sees_only_their_projects_and_can_start_a_new_one(self):
        self.client.force_login(self.client_user)

        response = self.client.get(reverse("projects:list"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Brand refresh")
        self.assertContains(response, "GHS 90.00")
        self.assertContains(response, f'href="{reverse("projects:create")}"')
        self.assertEqual(response.context["project_counts"]["total"], 1)
        self.assertEqual(response.context["project_counts"]["active"], 1)
        self.assertNotContains(response, "Private project")

    def test_freelancer_sees_their_projects_without_client_creation_action(self):
        self.client.force_login(self.freelancer)

        response = self.client.get(reverse("projects:list"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Brand refresh")
        self.assertNotContains(response, "New project")

    def test_empty_client_list_offers_project_creation(self):
        empty_client = User.objects.create_user(
            username="empty-list-client",
            email="empty-list-client@example.com",
            password="test-password",
            role=User.Role.CLIENT,
        )
        self.client.force_login(empty_client)

        response = self.client.get(reverse("projects:list"))

        self.assertContains(response, "No projects yet")
        self.assertContains(response, "Create your first project")
        self.assertContains(response, f'href="{reverse("projects:create")}"')

    def test_project_list_requires_authentication(self):
        response = self.client.get(reverse("projects:list"))

        self.assertEqual(response.status_code, 302)


@override_settings(
    STORAGES={
        "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
        "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
    }
)
class ProjectJoinViewTests(TestCase):
    def setUp(self):
        self.client_user = User.objects.create_user(
            username="client",
            email="client@example.com",
            password="test-password",
            role=User.Role.CLIENT,
        )
        self.project = Project.objects.create(client=self.client_user, title="Website")
        self.join_url = reverse("projects:join", args=[self.project.invite_code])

    def make_freelancer(self, username):
        return User.objects.create_user(
            username=username,
            email=f"{username}@example.com",
            password="test-password",
            role=User.Role.FREELANCER,
        )

    def test_invitation_page_shows_project_scope_and_accept_action(self):
        freelancer = self.make_freelancer("invited-freelancer")
        self.project.description = "Build a responsive brand website."
        self.project.save(update_fields=["description"])
        Milestone.objects.create(
            project=self.project,
            title="Homepage design",
            description="Deliver desktop and mobile layouts.",
            amount=25000,
        )
        self.client.force_login(freelancer)

        response = self.client.get(self.join_url)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Project invitation")
        self.assertContains(response, "Build a responsive brand website.")
        self.assertContains(response, "Homepage design")
        self.assertContains(response, "GHS 250.00")
        self.assertContains(response, "Accept invitation and join")

    def test_login_is_required_to_view_or_join_project(self):
        response = self.client.get(self.join_url)
        self.assertEqual(response.status_code, 302)

        response = self.client.post(self.join_url)
        self.assertEqual(response.status_code, 302)
        self.project.refresh_from_db()
        self.assertIsNone(self.project.freelancer_id)

    def test_freelancer_can_claim_unassigned_project(self):
        freelancer = self.make_freelancer("freelancer")
        self.client.force_login(freelancer)

        response = self.client.post(self.join_url)

        self.project.refresh_from_db()
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, self.project.get_absolute_url())
        self.assertEqual(self.project.freelancer_id, freelancer.pk)

    def test_claim_does_not_replace_an_existing_freelancer(self):
        existing_freelancer = self.make_freelancer("existing")
        other_freelancer = self.make_freelancer("other")
        self.project.freelancer = existing_freelancer
        self.project.save(update_fields=["freelancer"])
        self.client.force_login(other_freelancer)

        page = self.client.get(self.join_url)
        self.assertContains(page, "Freelancer already assigned")
        self.assertNotContains(page, "Accept invitation and join")

        response = self.client.post(self.join_url)

        self.project.refresh_from_db()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.project.freelancer_id, existing_freelancer.pk)

    def test_claim_does_not_overwrite_assignment_made_after_initial_read(self):
        joining_freelancer = self.make_freelancer("joining")
        competing_freelancer = self.make_freelancer("competing")
        self.client.force_login(joining_freelancer)
        project_filter = Project.objects.filter

        def claim_before_join_update(*args, **kwargs):
            if kwargs.get("pk") == self.project.pk and kwargs.get("freelancer__isnull"):
                project_filter(pk=self.project.pk).update(
                    freelancer_id=competing_freelancer.pk,
                    updated_at=timezone.now(),
                )
            return project_filter(*args, **kwargs)

        with mock.patch(
            "apps.projects.views.Project.objects.filter",
            side_effect=claim_before_join_update,
        ):
            response = self.client.post(self.join_url)

        self.project.refresh_from_db()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.project.freelancer_id, competing_freelancer.pk)

    def test_cancelled_project_cannot_be_joined(self):
        freelancer = self.make_freelancer("after-cancel")
        self.project.status = Project.Status.CANCELLED
        self.project.save(update_fields=["status"])
        self.client.force_login(freelancer)

        page = self.client.get(self.join_url)
        self.assertContains(page, "This project is closed")
        self.assertNotContains(page, "Accept invitation and join")

        response = self.client.post(self.join_url)

        self.project.refresh_from_db()
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(self.project.freelancer_id)

    def test_non_freelancer_cannot_claim_project(self):
        self.client.force_login(self.client_user)

        page = self.client.get(self.join_url)
        self.assertContains(page, "Freelancer account required")
        self.assertNotContains(page, "Accept invitation and join")

        response = self.client.post(self.join_url)

        self.project.refresh_from_db()
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(self.project.freelancer_id)


@override_settings(
    STORAGES={
        "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
        "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
    }
)
class ProjectCancellationTests(TestCase):
    def setUp(self):
        self.client_user = User.objects.create_user(
            username="client",
            email="client@example.com",
            password="test-password",
            role=User.Role.CLIENT,
        )
        self.freelancer = User.objects.create_user(
            username="freelancer",
            email="freelancer@example.com",
            password="test-password",
            role=User.Role.FREELANCER,
        )
        self.project = Project.objects.create(
            client=self.client_user, freelancer=self.freelancer, title="Website"
        )

    def make_milestone(self, title="Work"):
        return Milestone.objects.create(project=self.project, title=title, amount=10000)

    def add_funding_history(self, milestone, status=Transaction.Status.SUCCESS):
        txn = Transaction.objects.create(
            milestone=milestone,
            kind=Transaction.Kind.FUNDING,
            status=status,
            reference=f"funding-{milestone.pk}-{status}",
            amount=milestone.amount,
        )
        if status == Transaction.Status.SUCCESS:
            LedgerEntry.objects.create(
                milestone=milestone,
                transaction=txn,
                entry_type=LedgerEntry.EntryType.ESCROW_IN,
                amount=milestone.amount,
            )
        return txn

    def test_client_cancellation_cancels_milestones_and_preserves_failed_payment_history(self):
        milestone = self.make_milestone()
        txn = self.add_funding_history(milestone, Transaction.Status.FAILED)
        self.client.force_login(self.client_user)

        response = self.client.post(reverse("projects:cancel", args=[self.project.pk]))

        self.project.refresh_from_db()
        milestone.refresh_from_db()
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.project.status, Project.Status.CANCELLED)
        self.assertEqual(milestone.status, Milestone.Status.CANCELLED)
        self.assertTrue(Transaction.objects.filter(pk=txn.pk).exists())
        self.assertTrue(ActivityLog.objects.filter(milestone=milestone).exists())

    def test_client_cannot_cancel_while_checkout_is_pending(self):
        milestone = self.make_milestone()
        self.add_funding_history(milestone, Transaction.Status.PENDING)
        self.client.force_login(self.client_user)

        response = self.client.post(reverse("projects:cancel", args=[self.project.pk]))

        self.project.refresh_from_db()
        milestone.refresh_from_db()
        self.assertEqual(response.status_code, 302)
        self.assertNotEqual(self.project.status, Project.Status.CANCELLED)
        self.assertEqual(milestone.status, Milestone.Status.PENDING_FUNDING)

    def test_client_cannot_cancel_after_funding(self):
        milestone = self.make_milestone()
        self.add_funding_history(milestone)
        milestone.status = Milestone.Status.FUNDED
        milestone.save(update_fields=["status"])
        self.client.force_login(self.client_user)

        self.client.post(reverse("projects:cancel", args=[self.project.pk]))

        self.project.refresh_from_db()
        self.assertNotEqual(self.project.status, Project.Status.CANCELLED)

    def test_client_cannot_cancel_after_work_is_submitted(self):
        milestone = self.make_milestone()
        milestone.status = Milestone.Status.SUBMITTED
        milestone.submitted_at = timezone.now()
        milestone.save(update_fields=["status", "submitted_at"])
        self.client.force_login(self.client_user)

        self.client.post(reverse("projects:cancel", args=[self.project.pk]))

        self.project.refresh_from_db()
        self.assertNotEqual(self.project.status, Project.Status.CANCELLED)

    def test_assigned_freelancer_can_withdraw_before_funding_without_losing_history(self):
        milestone = self.make_milestone()
        txn = self.add_funding_history(milestone, Transaction.Status.FAILED)
        self.client.force_login(self.freelancer)

        response = self.client.post(reverse("projects:withdraw", args=[self.project.pk]))

        self.project.refresh_from_db()
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse("dashboard"))
        self.assertIsNone(self.project.freelancer_id)
        self.assertEqual(self.project.status, Project.Status.DRAFT)
        self.assertTrue(Transaction.objects.filter(pk=txn.pk).exists())

    def test_freelancer_cannot_withdraw_after_funding(self):
        milestone = self.make_milestone()
        self.add_funding_history(milestone)
        milestone.status = Milestone.Status.FUNDED
        milestone.save(update_fields=["status"])
        self.client.force_login(self.freelancer)

        self.client.post(reverse("projects:withdraw", args=[self.project.pk]))

        self.project.refresh_from_db()
        self.assertEqual(self.project.freelancer_id, self.freelancer.pk)

    def test_untouched_milestone_can_be_deleted(self):
        milestone = self.make_milestone()
        self.client.force_login(self.client_user)

        response = self.client.post(reverse("projects:remove_milestone", args=[milestone.pk]))

        self.project.refresh_from_db()
        self.assertEqual(response.status_code, 302)
        self.assertFalse(Milestone.objects.filter(pk=milestone.pk).exists())
        self.assertEqual(self.project.status, Project.Status.CANCELLED)

    def test_failed_checkout_milestone_is_cancelled_without_deleting_history(self):
        milestone = self.make_milestone()
        txn = self.add_funding_history(milestone, Transaction.Status.FAILED)
        self.client.force_login(self.client_user)

        self.client.post(reverse("projects:remove_milestone", args=[milestone.pk]))

        milestone.refresh_from_db()
        self.project.refresh_from_db()
        self.assertEqual(milestone.status, Milestone.Status.CANCELLED)
        self.assertEqual(self.project.status, Project.Status.CANCELLED)
        self.assertTrue(Transaction.objects.filter(pk=txn.pk).exists())

    def test_milestone_with_pending_or_successful_payment_cannot_be_removed(self):
        milestone = self.make_milestone()
        self.add_funding_history(milestone, Transaction.Status.PENDING)
        self.client.force_login(self.client_user)

        self.client.post(reverse("projects:remove_milestone", args=[milestone.pk]))

        self.assertTrue(Milestone.objects.filter(pk=milestone.pk).exists())

        Transaction.objects.filter(milestone=milestone).update(status=Transaction.Status.FAILED)
        self.add_funding_history(milestone)
        milestone.status = Milestone.Status.FUNDED
        milestone.save(update_fields=["status"])
        self.client.post(reverse("projects:remove_milestone", args=[milestone.pk]))
        milestone.refresh_from_db()
        self.assertEqual(milestone.status, Milestone.Status.FUNDED)
