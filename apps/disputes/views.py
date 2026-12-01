from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.payments.services import refund_milestone, release_milestone
from apps.projects.models import Milestone
from apps.projects.services import InvalidTransitionError, transition

from .models import Dispute


@login_required
@require_POST
def raise_dispute(request, pk):
    m = get_object_or_404(Milestone, pk=pk)
    if not m.project.is_party(request.user):
        raise PermissionDenied
    reason = request.POST.get("reason", "").strip()
    if not reason:
        messages.error(request, "Please describe the problem.")
        return redirect(m.project)
    try:
        with transaction.atomic():
            transition(
                m.pk,
                Milestone.Status.DISPUTED,
                actor=request.user,
                note="Dispute raised — funds frozen",
            )
            Dispute.objects.create(milestone=m, raised_by=request.user, reason=reason)
        messages.warning(request, "Dispute opened. Funds are frozen until it's resolved.")
    except InvalidTransitionError as exc:
        messages.error(request, str(exc))
    return redirect(m.project)


@login_required
@require_POST
def resolve_dispute(request, pk, outcome):
    """Staff (admin) decides: release to freelancer or refund the client."""
    if not request.user.is_staff:
        raise PermissionDenied
    d = get_object_or_404(Dispute, pk=pk, status=Dispute.Status.OPEN)
    note = request.POST.get("note", "")
    if outcome == "release":
        transition(
            d.milestone_id,
            Milestone.Status.APPROVED,
            actor=request.user,
            note=f"Dispute resolved: {note}",
        )
        release_milestone(d.milestone_id, actor=request.user)
        d.status = Dispute.Status.RESOLVED_RELEASE
    elif outcome == "refund":
        refund_milestone(d.milestone_id, actor=request.user, note=f"Dispute resolved: {note}")
        d.status = Dispute.Status.RESOLVED_REFUND
    else:
        raise PermissionDenied
    d.resolution_note, d.resolved_by, d.resolved_at = note, request.user, timezone.now()
    d.save()
    messages.success(request, "Dispute resolved.")
    return redirect(d.milestone.project)
