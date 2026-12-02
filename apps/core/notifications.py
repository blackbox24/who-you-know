from datetime import datetime, time, timedelta

from django.conf import settings
from django.core.mail import send_mail
from django.db import transaction
from django.utils import timezone

from .models import EmailOutbox

MAX_EMAIL_ATTEMPTS = 8


def _queue_email(dedupe_key, kind, recipient, subject, body):
    if not recipient:
        return False
    _, created = EmailOutbox.objects.get_or_create(
        dedupe_key=dedupe_key,
        defaults={
            "kind": kind,
            "recipient": recipient,
            "subject": subject,
            "body": body,
        },
    )
    return created


def _project_url(milestone):
    return f"{settings.SITE_URL.rstrip('/')}{milestone.project.get_absolute_url()}"


def _party_recipients(milestone):
    return [
        milestone.project.client,
        *([milestone.project.freelancer] if milestone.project.freelancer else []),
    ]


def _queue_milestone_notice(milestone, event, subject, body, recipients):
    queued = 0
    for recipient in recipients:
        queued += _queue_email(
            f"milestone:{milestone.pk}:{event}:user:{recipient.pk}",
            event,
            recipient.email,
            subject,
            body,
        )
    return queued


def _queue_ops_notice(milestone, event, subject, body):
    return _queue_email(
        f"milestone:{milestone.pk}:{event}:ops",
        event,
        settings.OPS_EMAIL,
        subject,
        body,
    )


def queue_provider_fee_shortfall_notice(payment_transaction):
    from .models import EmailOutbox

    if not settings.OPS_EMAIL:
        return False
    milestone = payment_transaction.milestone
    _, created = EmailOutbox.objects.get_or_create(
        dedupe_key=f"payment:{payment_transaction.pk}:provider-fee-shortfall",
        defaults={
            "kind": "provider-fee-shortfall",
            "recipient": settings.OPS_EMAIL,
            "subject": f"Paystack fee exceeds client surcharge: {milestone.title}",
            "body": (
                f"Paystack charged {payment_transaction.fees} minor units in fees, "
                f"but the client surcharge was {payment_transaction.client_fee_amount} "
                f"minor units for transaction {payment_transaction.reference}.\n"
                f"Project: {_project_url(milestone)}"
            ),
        },
    )
    return created


def queue_dispute_response_notices(dispute):
    milestone = dispute.milestone
    project_url = _project_url(milestone)
    queued = _queue_email(
        f"dispute:{dispute.pk}:response:user:{dispute.raised_by_id}",
        "dispute-response-received",
        dispute.raised_by.email,
        f"Response received: {milestone.title}",
        f"The other party responded to the dispute about {milestone.title}. "
        f"An admin will review the case.\n\nProject: {project_url}",
    )
    queued += _queue_ops_notice(
        milestone,
        f"dispute-response-received-{dispute.pk}",
        f"Dispute response received: {milestone.title}",
        f"Dispute {dispute.pk} for {milestone.title} now has a response and is ready "
        f"for admin review.\n{project_url}",
    )
    return queued


def _funding_inactivity_at(milestone):
    if milestone.due_date:
        due_at = timezone.make_aware(
            datetime.combine(milestone.due_date + timedelta(days=1), time.min)
        )
        return max(due_at, milestone.funded_at)
    return milestone.funded_at + timedelta(days=30)


def schedule_lifecycle_notices(now=None):
    from apps.disputes.models import Dispute
    from apps.projects.models import Milestone

    now = now or timezone.now()
    queued = 0
    milestones = Milestone.objects.select_related(
        "project__client", "project__freelancer"
    ).filter(project__freelancer__isnull=False)

    for milestone in milestones:
        project_url = _project_url(milestone)
        if (
            milestone.status == Milestone.Status.FUNDED
            and milestone.funded_at
            and milestone.submitted_at is None
        ):
            trigger_at = _funding_inactivity_at(milestone)
            if now >= trigger_at:
                deadline = trigger_at + timedelta(days=7)
                queued += _queue_milestone_notice(
                    milestone,
                    "funded-inactivity-initial",
                    f"Milestone overdue: {milestone.title}",
                    f"{milestone.title} for project {milestone.project.title} is funded but has "
                    f"no submitted work recorded. Please submit work or open a dispute by "
                    f"{deadline:%Y-%m-%d}. No automatic refund or payout will occur.\n\n"
                    f"Project: {project_url}",
                    _party_recipients(milestone),
                )
                if now >= trigger_at + timedelta(days=5):
                    queued += _queue_milestone_notice(
                        milestone,
                        "funded-inactivity-reminder",
                        f"Reminder: milestone {milestone.title} needs attention",
                        f"Please submit work or open a dispute for {milestone.title} by "
                        f"{deadline:%Y-%m-%d}. Silence will trigger manual review, not an "
                        f"automatic refund or payout.\n\nProject: {project_url}",
                        _party_recipients(milestone),
                    )
                if now >= deadline:
                    queued += _queue_ops_notice(
                        milestone,
                        "funded-inactivity-escalation",
                        f"Manual review required: {milestone.title}",
                        f"Milestone {milestone.title} on project {milestone.project.title} "
                        f"has passed the 7-day inactivity notice window.\n{project_url}",
                    )

        if milestone.status == Milestone.Status.SUBMITTED and milestone.submitted_at:
            review_deadline = milestone.submitted_at + timedelta(days=7)
            queued += _queue_milestone_notice(
                milestone,
                "submission-review-initial",
                f"Work submitted: review {milestone.title}",
                f"Work was submitted for {milestone.title} on project "
                f"{milestone.project.title}. Please review it by {review_deadline:%Y-%m-%d}. "
                f"If no decision is recorded, the case will be escalated for manual review; "
                f"there will be no automatic release or refund.\n\nProject: {project_url}",
                [milestone.project.client],
            )
            if now >= milestone.submitted_at + timedelta(days=5):
                queued += _queue_email(
                    f"milestone:{milestone.pk}:submission-review-reminder:"
                    f"user:{milestone.project.client_id}",
                    "submission-review-reminder",
                    milestone.project.client.email,
                    f"Reminder: review {milestone.title}",
                    f"Please review the submission for {milestone.title} by "
                    f"{review_deadline:%Y-%m-%d}.\n\nProject: {project_url}",
                )
            if now >= review_deadline:
                queued += _queue_ops_notice(
                    milestone,
                    "submission-review-escalation",
                    f"Manual review required: {milestone.title}",
                    f"The client has not reviewed submitted work for {milestone.title} on "
                    f"project {milestone.project.title} within 7 days.\n{project_url}",
                )

    disputes = Dispute.objects.select_related(
        "milestone__project__client",
        "milestone__project__freelancer",
        "raised_by",
        "responded_by",
    ).filter(status=Dispute.Status.OPEN)
    for dispute in disputes:
        milestone = dispute.milestone
        project_url = _project_url(milestone)
        respondent = (
            milestone.project.freelancer
            if dispute.raised_by_id == milestone.project.client_id
            else milestone.project.client
        )
        response_deadline = dispute.created_at + timedelta(days=7)
        queued += _queue_email(
            f"dispute:{dispute.pk}:opened:user:{respondent.pk}",
            "dispute-opened",
            respondent.email,
            f"Dispute opened: {milestone.title}",
            f"{dispute.raised_by.get_full_name() or dispute.raised_by.username} opened a "
            f"dispute for {milestone.title}. Please submit a response by "
            f"{response_deadline:%Y-%m-%d}. Funds remain frozen while the dispute is open.\n\n"
            f"Project: {project_url}",
        )
        queued += _queue_ops_notice(
            milestone,
            f"dispute-opened-{dispute.pk}",
            f"New dispute: {milestone.title}",
            f"Dispute {dispute.pk} was opened by {dispute.raised_by}. "
            f"Review it in the admin after the response window or once the other party responds."
            f"\n{project_url}",
        )
        if dispute.responded_at:
            queued += queue_dispute_response_notices(dispute)
        elif now >= dispute.created_at + timedelta(days=5):
            queued += _queue_email(
                f"dispute:{dispute.pk}:response-reminder:user:{respondent.pk}",
                "dispute-response-reminder",
                respondent.email,
                f"Reminder: respond to dispute for {milestone.title}",
                f"Please respond to the dispute for {milestone.title} by "
                f"{response_deadline:%Y-%m-%d}.\n\nProject: {project_url}",
            )
        if not dispute.responded_at and now >= response_deadline:
            queued += _queue_ops_notice(
                milestone,
                f"dispute-response-escalation-{dispute.pk}",
                f"Dispute response window passed: {milestone.title}",
                f"Dispute {dispute.pk} for {milestone.title} has had no response within "
                f"7 calendar days. It is ready for admin review.\n{project_url}",
            )

    return queued


def dispatch_due_emails(now=None, limit=100):
    now = now or timezone.now()
    stale_claim = now - timedelta(minutes=15)
    EmailOutbox.objects.filter(
        status=EmailOutbox.Status.SENDING, claimed_at__lt=stale_claim
    ).update(status=EmailOutbox.Status.PENDING, claimed_at=None, next_attempt_at=now)

    sent = 0
    failed = 0
    due_ids = EmailOutbox.objects.filter(
        status=EmailOutbox.Status.PENDING, next_attempt_at__lte=now
    ).order_by("created_at").values_list("pk", flat=True)[:limit]
    for email_id in due_ids:
        with transaction.atomic():
            message = EmailOutbox.objects.select_for_update().get(pk=email_id)
            if (
                message.status != EmailOutbox.Status.PENDING
                or message.next_attempt_at > now
            ):
                continue
            message.status = EmailOutbox.Status.SENDING
            message.claimed_at = now
            message.attempts += 1
            message.save(update_fields=["status", "claimed_at", "attempts"])

        try:
            delivered = send_mail(
                message.subject,
                message.body,
                settings.DEFAULT_FROM_EMAIL,
                [message.recipient],
                fail_silently=False,
            )
            if delivered != 1:
                raise RuntimeError("Email backend did not confirm delivery")
        except Exception as exc:
            retrying = message.attempts < MAX_EMAIL_ATTEMPTS
            delay_seconds = min(60 * 2 ** (message.attempts - 1), 3600)
            EmailOutbox.objects.filter(pk=message.pk).update(
                status=EmailOutbox.Status.PENDING if retrying else EmailOutbox.Status.FAILED,
                claimed_at=None,
                next_attempt_at=now + timedelta(seconds=delay_seconds) if retrying else now,
                last_error=repr(exc),
            )
            failed += 1
        else:
            EmailOutbox.objects.filter(pk=message.pk).update(
                status=EmailOutbox.Status.SENT,
                claimed_at=None,
                sent_at=timezone.now(),
                last_error="",
            )
            sent += 1
    return sent, failed
