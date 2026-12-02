from datetime import timedelta

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.core.notifications import queue_dispute_response_notices
from apps.payments import paystack
from apps.payments.models import Transaction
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
def respond_dispute(request, pk):
    reason = request.POST.get("response_note", "").strip()
    if not reason:
        messages.error(request, "Please describe your response.")
        return redirect("dashboard")

    with transaction.atomic():
        dispute = get_object_or_404(
            Dispute.objects.select_for_update().select_related(
                "milestone__project__client", "milestone__project__freelancer", "raised_by"
            ),
            pk=pk,
        )
        milestone = dispute.milestone
        if not milestone.project.is_party(request.user):
            raise PermissionDenied
        if dispute.raised_by_id == request.user.pk:
            raise PermissionDenied("Only the other party can respond to a dispute")
        if dispute.status != Dispute.Status.OPEN:
            messages.error(request, "This dispute is no longer open for responses.")
            return redirect(milestone.project)
        if dispute.responded_at:
            messages.error(request, "A response has already been submitted.")
            return redirect(milestone.project)
        if timezone.now() > dispute.created_at + timedelta(days=7):
            messages.error(request, "The 7-day response window has closed.")
            return redirect(milestone.project)

        dispute.response_note = reason
        dispute.responded_by = request.user
        dispute.responded_at = timezone.now()
        dispute.save(update_fields=["response_note", "responded_by", "responded_at"])
        queue_dispute_response_notices(dispute)

    messages.success(request, "Your response was recorded and sent for admin review.")
    return redirect(milestone.project)


@login_required
@require_POST
def resolve_dispute(request, pk, outcome):
    """Staff (admin) decides: release to freelancer or refund the client."""
    if not request.user.is_staff:
        raise PermissionDenied
    if outcome not in {"release", "refund"}:
        raise PermissionDenied
    note = request.POST.get("note", "")
    with transaction.atomic():
        d = get_object_or_404(
            Dispute.objects.select_for_update(), pk=pk, status=Dispute.Status.OPEN
        )
        if not d.responded_at and timezone.now() < d.created_at + timedelta(days=7):
            messages.error(
                request,
                "Wait for the other party's response or the 7-day response window to end.",
            )
            return redirect(d.milestone.project)
        if outcome == "release":
            transition(
                d.milestone_id,
                Milestone.Status.APPROVED,
                actor=request.user,
                note=f"Dispute resolution: {note}",
            )
            d.status = Dispute.Status.PENDING_RELEASE
        else:
            d.status = Dispute.Status.PENDING_REFUND
        d.resolution_note = note
        d.resolved_by = request.user
        d.resolved_at = None
        d.save(update_fields=["status", "resolution_note", "resolved_by", "resolved_at"])

    try:
        if outcome == "release":
            txn = release_milestone(d.milestone_id, actor=request.user)
        else:
            txn = refund_milestone(
                d.milestone_id,
                actor=request.user,
                note=f"Dispute resolution: {note}",
                refund_client_fee=request.POST.get("refund_client_fee") == "yes",
            )
    except (InvalidTransitionError, ValueError, paystack.PaystackError) as exc:
        messages.error(request, f"Resolution is still pending confirmation: {exc}")
        return redirect(d.milestone.project)

    if txn.status == Transaction.Status.SUCCESS:
        messages.success(request, "Dispute resolved after the payment was confirmed.")
    elif txn.status == Transaction.Status.FAILED:
        messages.warning(request, "Refund failed. Review it in the admin before retrying.")
    else:
        messages.info(request, "Dispute resolution is pending Paystack confirmation.")
    return redirect(d.milestone.project)
