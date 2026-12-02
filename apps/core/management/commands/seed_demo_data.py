from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils.crypto import get_random_string

from apps.accounts.models import User
from apps.projects.models import Milestone, Project

CLIENTS = (
    ("Ama", "Mensah"),
    ("Kojo", "Owusu"),
    ("Esi", "Boateng"),
    ("Yaw", "Asante"),
)
FREELANCERS = (
    ("Abena", "Kwarteng"),
    ("Kwame", "Osei"),
    ("Akosua", "Adjei"),
    ("Kofi", "Appiah"),
    ("Efua", "Agyeman"),
)


class Command(BaseCommand):
    help = "Create demo users, projects, and milestones (only when DEBUG is enabled)."

    def add_arguments(self, parser):
        parser.add_argument(
            "--password",
            help="Set this password for newly created demo accounts; otherwise generate passwords.",
        )

    def handle(self, *args, **options):
        if not settings.DEBUG:
            raise CommandError("Refusing to seed demo data unless DEBUG is enabled.")

        credentials = []
        supplied_password = options["password"]
        with transaction.atomic():
            admin, created, password = self._get_or_create_user(
                username="who-you-know-admin",
                email="admin@example.test",
                first_name="Who You Know",
                last_name="Admin",
                role=User.Role.CLIENT,
                superuser=True,
                supplied_password=supplied_password,
            )
            if created:
                credentials.append((admin.username, admin.email, password))

            clients = []
            for index, (first_name, last_name) in enumerate(CLIENTS, start=1):
                client, created, password = self._get_or_create_user(
                    username=f"client{index}",
                    email=f"client{index}@example.test",
                    first_name=first_name,
                    last_name=last_name,
                    role=User.Role.CLIENT,
                    supplied_password=supplied_password,
                )
                clients.append(client)
                if created:
                    credentials.append((client.username, client.email, password))

            freelancers = []
            for index, (first_name, last_name) in enumerate(FREELANCERS, start=1):
                freelancer, created, password = self._get_or_create_user(
                    username=f"freelancer{index}",
                    email=f"freelancer{index}@example.test",
                    first_name=first_name,
                    last_name=last_name,
                    role=User.Role.FREELANCER,
                    supplied_password=supplied_password,
                )
                freelancers.append(freelancer)
                if created:
                    credentials.append((freelancer.username, freelancer.email, password))

            project_count = 0
            milestone_count = 0
            for client_index, client in enumerate(clients):
                for project_index in range(2):
                    project_number = client_index * 2 + project_index
                    freelancer = freelancers[project_number % len(freelancers)]
                    title = f"Demo Project {client_index + 1}.{project_index + 1}"
                    project, _ = Project.objects.get_or_create(
                        client=client,
                        title=title,
                        defaults={
                            "freelancer": freelancer,
                            "description": "Seeded demo project for local development.",
                            "currency": settings.WHO_YOU_KNOW_CURRENCY,
                        },
                    )
                    project_count += 1
                    _, created = Milestone.objects.get_or_create(
                        project=project,
                        title="Demo Milestone 1",
                        defaults={
                            "order": 1,
                            "description": "First milestone for the seeded demo project.",
                            "amount": 50000 + project_number * 10000,
                        },
                    )
                    milestone_count += int(created)

        self.stdout.write(
            self.style.SUCCESS(
                f"Seed data ready: 1 admin, 4 clients, 5 freelancers, "
                f"{project_count} projects, {milestone_count} new milestones."
            )
        )
        if credentials:
            self.stdout.write("Credentials for newly created accounts:")
            for username, email, password in credentials:
                self.stdout.write(f"{username} ({email}): {password}")
        else:
            self.stdout.write("Existing demo accounts were reused; their passwords were unchanged.")

    def _get_or_create_user(
        self,
        *,
        username,
        email,
        first_name,
        last_name,
        role,
        supplied_password=None,
        superuser=False,
    ):
        existing = User.objects.filter(username=username).first()
        if existing:
            if (
                existing.email != email
                or existing.role != role
                or existing.is_superuser != superuser
                or (superuser and not existing.is_staff)
            ):
                raise CommandError(
                    f"Existing user {username!r} does not match the expected demo account."
                )
            return existing, False, None

        password = supplied_password or get_random_string(32)
        user_fields = {
            "username": username,
            "email": email,
            "first_name": first_name,
            "last_name": last_name,
            "role": role,
        }
        if superuser:
            user = User.objects.create_superuser(password=password, **user_fields)
        else:
            user = User.objects.create_user(password=password, **user_fields)
        return user, True, password
