from django.contrib.auth.decorators import login_required
from django.db.models import Q, Sum
from django.shortcuts import redirect, render

from apps.payments.models import LedgerEntry, Transaction
from apps.projects.models import Milestone, Project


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
