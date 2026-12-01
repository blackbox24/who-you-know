"""Milestone state machine. All status changes go through `transition()`."""

from django.db import transaction
from django.utils import timezone

from .models import ActivityLog, Milestone


class InvalidTransitionError(Exception):
    pass


TIMESTAMP_FIELDS = {
    Milestone.Status.FUNDED: "funded_at",
    Milestone.Status.SUBMITTED: "submitted_at",
    Milestone.Status.APPROVED: "approved_at",
    Milestone.Status.RELEASED: "released_at",
}


def transition(milestone_id, new_status, actor=None, note="", **fields):
    """Lock the row, check the move is allowed, apply it and write an audit entry.

    Returns the updated milestone. Raises InvalidTransitionError otherwise.
    """
    with transaction.atomic():
        m = Milestone.objects.select_for_update().get(pk=milestone_id)
        if not m.can_transition_to(new_status):
            raise InvalidTransitionError(
                f"Cannot move milestone {m.pk} from {m.status} to {new_status}"
            )
        old = m.status
        m.status = new_status
        for k, v in fields.items():
            setattr(m, k, v)
        ts = TIMESTAMP_FIELDS.get(new_status)
        if ts:
            setattr(m, ts, timezone.now())
        m.save()
        ActivityLog.objects.create(
            milestone=m, actor=actor, from_status=old, to_status=new_status, note=note
        )
        _sync_project_status(m.project)
        return m


def _sync_project_status(project):
    statuses = set(project.milestones.values_list("status", flat=True))
    terminal = {Milestone.Status.RELEASED, Milestone.Status.REFUNDED}
    if statuses and statuses <= terminal:
        project.status = project.Status.COMPLETED
    elif statuses - {Milestone.Status.PENDING_FUNDING}:
        project.status = project.Status.ACTIVE
    project.save(update_fields=["status", "updated_at"])
