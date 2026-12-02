from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import BigIntegerField, Count, Q, Sum, Value
from django.db.models.functions import Coalesce
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.payments import paystack
from apps.payments.fees import calculate_client_surcharge
from apps.payments.services import release_milestone

from .forms import MilestoneFormSet, ProjectForm, SubmitWorkForm
from .models import Milestone, Project
from .services import (
    InvalidTransitionError,
    can_close_project,
    transition,
    withdraw_from_project,
)
from .services import (
    cancel_project as cancel_project_service,
)
from .services import (
    remove_milestone as remove_milestone_service,
)

S = Milestone.Status


@login_required
def project_list(request):
    user_projects = Project.objects.filter(Q(client=request.user) | Q(freelancer=request.user))
    project_counts = user_projects.aggregate(
        total=Count("pk"),
        active=Count("pk", filter=Q(status=Project.Status.ACTIVE)),
        completed=Count("pk", filter=Q(status=Project.Status.COMPLETED)),
    )
    projects = (
        user_projects.select_related("client", "freelancer")
        .annotate(
            milestone_count=Count("milestones"),
            project_total=Coalesce(
                Sum("milestones__amount"),
                Value(0, output_field=BigIntegerField()),
            ),
        )
        .order_by("-updated_at")
    )
    return render(
        request,
        "projects/list.html",
        {"projects": projects, "project_counts": project_counts},
    )


@login_required
def project_create(request):
    if not request.user.is_client:
        raise PermissionDenied("Only clients create projects")
    project = Project(client=request.user, currency=settings.WHO_YOU_KNOW_CURRENCY)
    form = ProjectForm(request.POST or None, instance=project)
    formset = MilestoneFormSet(request.POST or None, instance=project)
    if request.method == "POST" and form.is_valid() and formset.is_valid():
        with transaction.atomic():
            form.save()
            for i, f in enumerate(formset.save(commit=False), start=1):
                f.order = i
                f.save()
        messages.success(request, "Project created. Share the invite link with your freelancer.")
        return redirect(project)
    return render(request, "projects/create.html", {"form": form, "formset": formset})


def _milestone_for(request, pk):
    m = get_object_or_404(Milestone.objects.select_related("project"), pk=pk)
    if not m.project.is_party(request.user):
        raise PermissionDenied
    return m


@login_required
def project_detail(request, pk):
    project = get_object_or_404(Project.objects.select_related("client", "freelancer"), pk=pk)
    if not project.is_party(request.user) and not request.user.is_staff:
        raise PermissionDenied
    milestones = list(
        project.milestones.prefetch_related(
            "activity", "transactions", "disputes__raised_by", "disputes__responded_by"
        )
    )
    for milestone in milestones:
        milestone.client_fee_quote = calculate_client_surcharge(milestone.amount, project.currency)
    close_allowed = (
        request.user in (project.client, project.freelancer)
        and can_close_project(project, milestones)
    )
    return render(
        request,
        "projects/detail.html",
        {
            "project": project,
            "milestones": milestones,
            "invite_url": request.build_absolute_uri(f"/projects/join/{project.invite_code}/"),
            "payout_mode": settings.PAYOUT_MODE,
            "can_close_project": close_allowed,
        },
    )


@login_required
def project_join(request, code):
    project = get_object_or_404(
        Project.objects.select_related("client", "freelancer").prefetch_related("milestones"),
        invite_code=code,
    )
    if request.method == "POST":
        if not request.user.is_freelancer:
            messages.error(request, "Only freelancer accounts can join a project.")
        else:
            claimed = Project.objects.filter(
                pk=project.pk,
                freelancer__isnull=True,
                status__in=[Project.Status.DRAFT, Project.Status.ACTIVE],
            ).update(freelancer_id=request.user.pk, updated_at=timezone.now())
            if claimed:
                messages.success(request, f"You joined “{project.title}”.")
                return redirect(project)

            project.refresh_from_db(fields=["freelancer"])
            if project.freelancer_id == request.user.pk:
                messages.info(request, "You have already joined this project.")
                return redirect(project)
            messages.error(request, "This project is unavailable or already has a freelancer.")
    return render(request, "projects/join.html", {"project": project})


@login_required
@require_POST
def project_cancel(request, pk):
    project = get_object_or_404(Project, pk=pk)
    if not request.user.is_client or project.client_id != request.user.pk:
        raise PermissionDenied
    try:
        cancel_project_service(project.pk, request.user)
    except ValueError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(
            request, "Project cancelled. Its milestone and payment history was preserved."
        )
    return redirect(project)


@login_required
@require_POST
def project_withdraw(request, pk):
    project = get_object_or_404(Project, pk=pk)
    if not request.user.is_freelancer or project.freelancer_id != request.user.pk:
        raise PermissionDenied
    try:
        withdraw_from_project(project.pk, request.user)
    except ValueError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, "You left the project before funding or work began.")
        return redirect("dashboard")
    return redirect(project)


@login_required
@require_POST
def milestone_remove(request, pk):
    milestone = get_object_or_404(Milestone.objects.select_related("project"), pk=pk)
    if not request.user.is_client or milestone.project.client_id != request.user.pk:
        raise PermissionDenied
    try:
        deleted = remove_milestone_service(milestone.pk, request.user)
    except ValueError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(
            request,
            "Milestone removed." if deleted else "Milestone cancelled to preserve its history.",
        )
    return redirect(milestone.project)


def _card(request, m):
    """Re-render one milestone card (HTMX swap target)."""
    m.refresh_from_db()
    m.client_fee_quote = calculate_client_surcharge(m.amount, m.project.currency)
    return render(
        request,
        "partials/milestone_card.html",
        {
            "m": m,
            "project": m.project,
            "payout_mode": settings.PAYOUT_MODE,
        },
    )


@login_required
def milestone_submit(request, pk):
    m = _milestone_for(request, pk)
    if request.user != m.project.freelancer:
        raise PermissionDenied
    form = SubmitWorkForm(request.POST or None, instance=m)
    if request.method == "POST" and form.is_valid():
        try:
            transition(
                m.pk,
                S.SUBMITTED,
                actor=request.user,
                note="Work submitted",
                submission_note=form.cleaned_data["submission_note"],
                submission_link=form.cleaned_data["submission_link"],
            )
        except InvalidTransitionError as exc:
            messages.error(request, str(exc))
        return _card(request, m)
    return render(request, "partials/submit_form.html", {"m": m, "form": form})


@login_required
@require_POST
def milestone_review(request, pk, decision):
    m = _milestone_for(request, pk)
    if request.user != m.project.client:
        raise PermissionDenied
    try:
        if decision == "approve":
            transition(m.pk, S.APPROVED, actor=request.user, note="Approved by client")
            release_milestone(m.pk, actor=request.user)
        elif decision == "changes":
            transition(
                m.pk,
                S.FUNDED,
                actor=request.user,
                note="Changes requested",
                review_note=request.POST.get("review_note", ""),
            )
        elif decision == "retry":
            release_milestone(m.pk, actor=request.user)
    except (InvalidTransitionError, ValueError, paystack.PaystackError) as exc:
        messages.error(request, f"Could not complete that: {exc}")
    return _card(request, m)
