from datetime import timedelta

from django.db.models import Q
from django.utils import timezone

from apps.disputes.models import Dispute
from apps.projects.models import Milestone, Project

from .models import AppNotificationRead


def build_app_notifications(user):
    if not user.is_authenticated:
        return {"app_notifications": [], "app_notification_count": 0}

    projects = Project.objects.filter(Q(client=user) | Q(freelancer=user))
    project_milestones = Milestone.objects.filter(project__in=projects)
    if user.is_client:
        milestones = project_milestones.filter(status=Milestone.Status.SUBMITTED)
        milestone_title = "Review submitted work"
        milestone_at = "submitted_at"
    elif user.is_freelancer:
        milestones = project_milestones.filter(status=Milestone.Status.FUNDED)
        milestone_title = "Start milestone work"
        milestone_at = "funded_at"
    else:
        milestones = project_milestones.none()
        milestone_title = ""
        milestone_at = "updated_at"

    disputes = (
        Dispute.objects.filter(
            milestone__project__in=projects,
            status=Dispute.Status.OPEN,
            responded_at__isnull=True,
            created_at__gte=timezone.now() - timedelta(days=7),
        )
        .exclude(raised_by=user)
        .select_related("milestone__project")
    )
    notices = [
        {
            "key": (
                f"milestone:{milestone.pk}:{milestone.status}:"
                f"{milestone.updated_at.isoformat()}"
            ),
            "title": milestone_title,
            "description": f"{milestone.project.title} · {milestone.title}",
            "url": milestone.project.get_absolute_url(),
            "created_at": getattr(milestone, milestone_at) or milestone.updated_at,
        }
        for milestone in milestones.select_related("project").order_by("-updated_at")[:5]
    ]
    notices.extend(
        {
            "key": (
                f"dispute:{dispute.pk}:{dispute.status}:"
                f"{dispute.created_at.isoformat()}"
            ),
            "title": "Respond to a dispute",
            "description": f"{dispute.milestone.project.title} · {dispute.milestone.title}",
            "url": dispute.milestone.project.get_absolute_url(),
            "created_at": dispute.created_at,
        }
        for dispute in disputes.order_by("-created_at")[:5]
    )
    notices.sort(key=lambda notice: notice["created_at"], reverse=True)
    notices = notices[:5]

    read_keys = set(
        AppNotificationRead.objects.filter(
            user=user,
            notification_key__in=[notice["key"] for notice in notices],
        ).values_list("notification_key", flat=True)
    )
    for notice in notices:
        notice["is_read"] = notice["key"] in read_keys

    return {
        "app_notifications": notices,
        "app_notification_count": milestones.count() + disputes.count(),
    }
