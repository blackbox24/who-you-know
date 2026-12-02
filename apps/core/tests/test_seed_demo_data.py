from io import StringIO

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings

from apps.accounts.models import User
from apps.projects.models import Project


@override_settings(DEBUG=True)
class SeedDemoDataTests(TestCase):
    def test_command_creates_expected_users_projects_and_milestones_idempotently(self):
        output = StringIO()
        call_command("seed_demo_data", stdout=output)

        self.assertEqual(User.objects.count(), 10)
        self.assertEqual(User.objects.filter(is_superuser=True).count(), 1)
        self.assertEqual(User.objects.filter(username__startswith="client").count(), 4)
        self.assertEqual(User.objects.filter(username__startswith="freelancer").count(), 5)
        self.assertEqual(Project.objects.count(), 8)
        for client in User.objects.filter(username__startswith="client"):
            client_projects = Project.objects.filter(client=client)
            self.assertEqual(client_projects.count(), 2)
            self.assertTrue(all(project.milestones.exists() for project in client_projects))
        self.assertIn("Credentials for newly created accounts:", output.getvalue())

        admin_password_hash = User.objects.get(username="who-you-know-admin").password
        call_command("seed_demo_data", stdout=StringIO())
        self.assertEqual(User.objects.count(), 10)
        self.assertEqual(Project.objects.count(), 8)
        self.assertEqual(
            User.objects.get(username="who-you-know-admin").password, admin_password_hash
        )

    @override_settings(DEBUG=False)
    def test_command_refuses_to_seed_when_debug_is_disabled(self):
        with self.assertRaises(CommandError):
            call_command("seed_demo_data", stdout=StringIO())
        self.assertEqual(User.objects.count(), 0)
