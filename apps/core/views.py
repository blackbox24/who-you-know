from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Q, Sum
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from apps.payments.models import LedgerEntry, Transaction
from apps.projects.models import Milestone, Project

from .models import AppNotificationRead
from .notification_feed import build_app_notifications


def home(request):
    if request.user.is_authenticated:
        return redirect("dashboard")
    return render(request, "core/home.html")


@login_required
def dashboard(request):
    u = request.user
    projects = Project.objects.filter(Q(client=u) | Q(freelancer=u)).prefetch_related("milestones")
    milestones = Milestone.objects.filter(project__in=projects)
    in_escrow = (
        LedgerEntry.objects.filter(milestone__in=milestones).aggregate(t=Sum("amount"))["t"] or 0
    )
    paid_out = (
        Transaction.objects.filter(
            milestone__in=milestones, kind="payout", status="success"
        ).aggregate(t=Sum("amount"))["t"]
        or 0
    )
    needs_action = milestones.filter(
        status=Milestone.Status.SUBMITTED if u.is_client else Milestone.Status.FUNDED
    )
    return render(
        request,
        "core/dashboard.html",
        {
            "projects": projects,
            "in_escrow": in_escrow / 100,
            "paid_out": paid_out / 100,
            "needs_action": needs_action,
            "transactions": Transaction.objects.filter(milestone__in=milestones).select_related(
                "milestone"
            )[:10],
        },
    )


@login_required
def transactions(request):
    user_projects = Project.objects.filter(Q(client=request.user) | Q(freelancer=request.user))
    user_transactions = (
        Transaction.objects.filter(milestone__project__in=user_projects)
        .select_related("milestone", "milestone__project")
    )
    return render(
        request,
        "core/transactions.html",
        {"transactions": user_transactions},
    )


@login_required
@require_POST
def notification_mark(request):
    notification_key = request.POST.get("notification_key", "")
    notification = next(
        (
            item
            for item in build_app_notifications(request.user)["app_notifications"]
            if item["key"] == notification_key
        ),
        None,
    )
    if notification is None:
        messages.info(request, "This notification is no longer active.")
        return redirect("dashboard")

    action = request.POST.get("action")
    if action not in {"open", "read", "unread"}:
        messages.error(request, "Could not update that notification.")
        return redirect("dashboard")

    receipt = AppNotificationRead.objects.filter(
        user=request.user,
        notification_key=notification_key,
    )
    if action == "unread":
        receipt.delete()
    else:
        AppNotificationRead.objects.get_or_create(
            user=request.user,
            notification_key=notification_key,
        )

    if action == "open":
        return redirect(notification["url"])

    next_url = request.POST.get("next", "")
    if url_has_allowed_host_and_scheme(
        next_url,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        return redirect(next_url)
    return redirect(reverse("dashboard"))
