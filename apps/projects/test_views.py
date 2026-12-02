from unittest import mock

from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.projects.models import Project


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

    def test_non_freelancer_cannot_claim_project(self):
        self.client.force_login(self.client_user)

        response = self.client.post(self.join_url)

        self.project.refresh_from_db()
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(self.project.freelancer_id)
