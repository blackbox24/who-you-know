"""Milestone state machine. All status changes go through `transition()`."""

from django.db import transaction
from django.utils import timezone

from .models import ActivityLog, Milestone, Project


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
    terminal = {
        Milestone.Status.RELEASED,
        Milestone.Status.REFUNDED,
        Milestone.Status.CANCELLED,
    }
    if statuses and statuses <= terminal:
        project.status = (
            project.Status.CANCELLED
            if statuses == {Milestone.Status.CANCELLED}
            else project.Status.COMPLETED
        )
    elif statuses - {Milestone.Status.PENDING_FUNDING, Milestone.Status.CANCELLED}:
        project.status = project.Status.ACTIVE
    project.save(update_fields=["status", "updated_at"])


def _lock_project_and_milestones(project_id):
    milestone_ids = list(
        Milestone.objects.filter(project_id=project_id).order_by("pk").values_list("pk", flat=True)
    )
    milestones = list(
        Milestone.objects.select_for_update().filter(pk__in=milestone_ids).order_by("pk")
    )
    project = Project.objects.select_for_update().get(pk=project_id)
    return project, milestones


def _assert_project_can_close(project, milestones):
    from apps.disputes.models import Dispute
    from apps.payments.models import LedgerEntry, Transaction

    if project.status in {Project.Status.CANCELLED, Project.Status.COMPLETED}:
        raise ValueError("This project is already completed or cancelled")
    if any(
        milestone.status not in {Milestone.Status.PENDING_FUNDING, Milestone.Status.CANCELLED}
        or milestone.submitted_at is not None
        or milestone.submission_note
        or milestone.submission_link
        for milestone in milestones
    ):
        raise ValueError("A project cannot be closed after funding or work submission")

    transactions = Transaction.objects.filter(milestone__project_id=project.pk)
    if transactions.filter(status=Transaction.Status.SUCCESS).exists():
        raise ValueError("A project with successful payments cannot be closed")
    if LedgerEntry.objects.filter(milestone__project_id=project.pk).exists():
        raise ValueError("A project with ledger history cannot be closed")
    if transactions.filter(status=Transaction.Status.PENDING).exists():
        raise ValueError("Wait for pending payments to be confirmed before closing this project")
    if Dispute.objects.filter(milestone__project_id=project.pk).exists():
        raise ValueError("Resolve the project's dispute before closing it")


def can_close_project(project, milestones):
    try:
        _assert_project_can_close(project, milestones)
    except ValueError:
        return False
    return True


def _cancel_if_no_active_milestones(project):
    statuses = set(project.milestones.values_list("status", flat=True))
    terminal = {Milestone.Status.RELEASED, Milestone.Status.REFUNDED, Milestone.Status.CANCELLED}
    if not statuses:
        project.status = Project.Status.CANCELLED
    elif statuses <= terminal:
        project.status = (
            Project.Status.CANCELLED
            if statuses == {Milestone.Status.CANCELLED}
            else Project.Status.COMPLETED
        )
    else:
        return
    project.save(update_fields=["status", "updated_at"])


def cancel_project(project_id, client):
    with transaction.atomic():
        project, milestones = _lock_project_and_milestones(project_id)
        if not client.is_client or project.client_id != client.pk:
            raise ValueError("Only the project client can cancel it")
        _assert_project_can_close(project, milestones)
        for milestone in milestones:
            if milestone.status == Milestone.Status.PENDING_FUNDING:
                transition(
                    milestone.pk,
                    Milestone.Status.CANCELLED,
                    actor=client,
                    note="Project cancelled before funding or work began",
                )
        project.status = Project.Status.CANCELLED
        project.save(update_fields=["status", "updated_at"])
    return project


def withdraw_from_project(project_id, freelancer):
    with transaction.atomic():
        project, milestones = _lock_project_and_milestones(project_id)
        if not freelancer.is_freelancer or project.freelancer_id != freelancer.pk:
            raise ValueError("Only the assigned freelancer can withdraw")
        _assert_project_can_close(project, milestones)
        project.freelancer = None
        project.status = Project.Status.DRAFT
        project.save(update_fields=["freelancer", "status", "updated_at"])
    return project


def remove_milestone(milestone_id, client):
    from apps.disputes.models import Dispute
    from apps.payments.models import Transaction

    with transaction.atomic():
        milestone = Milestone.objects.select_for_update().get(pk=milestone_id)
        project = Project.objects.select_for_update().get(pk=milestone.project_id)
        if not client.is_client or project.client_id != client.pk:
            raise ValueError("Only the project client can remove a milestone")
        if project.status in {Project.Status.CANCELLED, Project.Status.COMPLETED}:
            raise ValueError("Milestones cannot be removed from a completed or cancelled project")
        if milestone.status != Milestone.Status.PENDING_FUNDING:
            raise ValueError("A funded or active milestone cannot be removed")
        if milestone.submitted_at or milestone.submission_note or milestone.submission_link:
            raise ValueError("A milestone with submitted work cannot be removed")
        if Dispute.objects.filter(milestone=milestone).exists():
            raise ValueError("A milestone with dispute history cannot be removed")
        transactions = milestone.transactions.all()
        if transactions.filter(status=Transaction.Status.PENDING).exists():
            raise ValueError(
                "Wait for the pending payment to be confirmed before removing this milestone"
            )
        if (
            transactions.filter(status=Transaction.Status.SUCCESS).exists()
            or milestone.escrow_balance
        ):
            raise ValueError("A milestone with successful payment history cannot be removed")

        has_history = (
            transactions.exists()
            or milestone.ledger_entries.exists()
            or milestone.activity.exists()
        )
        if has_history:
            transition(
                milestone.pk,
                Milestone.Status.CANCELLED,
                actor=client,
                note="Milestone cancelled; prior transaction history preserved",
            )
            _cancel_if_no_active_milestones(project)
            return False

        milestone.delete()
        _cancel_if_no_active_milestones(project)
        return True
