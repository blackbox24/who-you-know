from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect
from django.views.decorators.http import require_POST

from apps.projects.models import Milestone

from . import paystack, services
from .models import Transaction


@login_required
@require_POST
def fund_milestone(request, pk):
    m = get_object_or_404(Milestone, pk=pk, project__client=request.user)
    try:
        url = services.start_funding(m, request.user)
    except (ValueError, paystack.PaystackError) as exc:
        messages.error(request, f"Could not start payment: {exc}")
        return redirect(m.project)
    if url is None:
        messages.success(request, "This milestone has already been funded.")
        return redirect(m.project)
    return redirect(url)


@login_required
def payment_callback(request):
    """Paystack redirects here after checkout. We verify server-side; the webhook is the backup."""
    ref = request.GET.get("reference", "")
    txn = get_object_or_404(Transaction, reference=ref, kind=Transaction.Kind.FUNDING)
    try:
        txn = services.confirm_funding(ref)
    except paystack.PaystackError:
        messages.warning(
            request, "Payment received — confirming with Paystack. Refresh in a moment."
        )
        return redirect(txn.milestone.project)
    if txn.status == Transaction.Status.SUCCESS:
        messages.success(request, "Milestone funded. The money is now held in escrow.")
    elif txn.status == Transaction.Status.PENDING:
        messages.warning(
            request,
            "Paystack is still confirming your payment. We will not start another checkout "
            "until its status is confirmed.",
        )
    else:
        messages.error(request, "Payment was not completed.")
    return redirect(txn.milestone.project)
