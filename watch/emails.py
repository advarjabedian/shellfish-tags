"""The alert emails: sign-up confirmation, change alerts and the weekly digest.

Plain text, short, one purpose each. Every alert and digest carries the agency caveat, the
sender's postal address (required for commercial email) and a one-click unsubscribe link, and is
not sent at all when no postal address is configured.
"""

import logging
from datetime import timedelta

from django.conf import settings
from django.core.mail import EmailMessage
from django.urls import reverse
from django.utils import timezone

from recalls.models import Recall

from .models import Area, FetchRun, StatusChange, Subscriber
from .sources import SOURCES

logger = logging.getLogger(__name__)

CAVEAT = (
    "This is each agency's own published status, copied as of the time shown. It can change at "
    "any hour. Always confirm with the agency before harvesting, buying or selling; nothing here "
    "says any shellfish is safe."
)


def _url(name, *args):
    return settings.SITE_URL + reverse(name, args=args)


def _local(dt):
    return timezone.localtime(dt).strftime("%b %d, %Y %I:%M %p").replace(" 0", " ")


def _footer(sub):
    return (
        f"\n--\n{CAVEAT}\n\n"
        f"You are getting this because {sub.email} signed up for shellfish closure alerts for "
        f"{', '.join(SOURCES[s].name for s in sub.state_list if s in SOURCES)}.\n"
        f"Unsubscribe: {_url('watch:unsubscribe', sub.token)}\n"
        f"{settings.MAIL_POSTAL_ADDRESS}\n"
    )


def _send(sub, subject, body):
    message = EmailMessage(subject, body, settings.DEFAULT_FROM_EMAIL, [sub.email], headers={
        "List-Unsubscribe": f"<{_url('watch:unsubscribe', sub.token)}>",
        "List-Unsubscribe-Post": "List-Unsubscribe=One-Click",
    })
    message.send(fail_silently=False)


def can_send():
    if settings.MAIL_POSTAL_ADDRESS or settings.DEBUG:
        return True
    logger.error("MAIL_POSTAL_ADDRESS is not set; alert emails are not sent.")
    return False


def send_confirmation(sub):
    body = (
        "Confirm your shellfish closure alerts\n\n"
        f"Someone (hopefully you) asked to get harvest-area closure alerts for "
        f"{', '.join(SOURCES[s].name for s in (sub.pending_state_list or sub.state_list) if s in SOURCES)} at this address.\n\n"
        f"Confirm here: {_url('watch:confirm', sub.token)}\n\n"
        "If you did not ask for this, ignore this email and nothing more will be sent.\n"
    )
    EmailMessage("Confirm your shellfish closure alerts", body, settings.DEFAULT_FROM_EMAIL, [sub.email]).send()


def _describe(change):
    area = change.area
    line = f"- {area.name} ({area.kind}): {change.summary.upper()}"
    if change.new_detail and change.new_status == Area.CLOSED:
        line += f". {change.new_detail}"
    return line + f"  [seen {_local(change.detected_at)}]"


def _recall_lines(recalls):
    return [f"- {r.title} (issued {r.published_on:%b %d, %Y}). {r.source_url}" for r in recalls]


def send_alerts(now=None):
    """Email each confirmed subscriber the changes in their states since their last alert,
    plus recalls entered since then. Returns the number of emails sent."""
    if not can_send():
        return 0
    now = now or timezone.now()
    sent = 0
    for sub in Subscriber.objects.filter(confirmed_at__isnull=False, unsubscribed_at__isnull=True):
        since = sub.last_alert_at or sub.confirmed_at
        changes = list(StatusChange.objects.filter(area__state__in=sub.state_list, detected_at__gt=since,
                                                   detected_at__lte=now).select_related("area"))
        recalls = list(Recall.objects.filter(active=True, created_at__gt=since, created_at__lte=now))
        if not changes and not recalls:
            continue
        parts = []
        for state in sub.state_list:
            lines = [_describe(c) for c in changes if c.area.state == state]
            if lines:
                parts.append(f"{SOURCES[state].name} ({SOURCES[state].agency}, {SOURCES[state].page}):\n" + "\n".join(lines))
        if recalls:
            parts.append("Recalls and advisories:\n" + "\n".join(_recall_lines(recalls)))
        n_closed = sum(c.new_status == Area.CLOSED for c in changes)
        n_open = sum(c.new_status == Area.OPEN for c in changes)
        bits = [f"{n_closed} closed" if n_closed else "", f"{n_open} reopened" if n_open else "",
                f"{len(recalls)} recall{'s' if len(recalls) != 1 else ''}" if recalls else ""]
        subject = "Shellfish alert: " + ", ".join(b for b in bits if b)
        body = "\n\n".join(parts) + f"\n\nAll current closures: {_url('watch:index')}\n" + _footer(sub)
        try:
            _send(sub, subject, body)
        except Exception:
            logger.exception("Alert to %s failed", sub.email)
            continue
        sub.last_alert_at = now
        sub.save(update_fields=["last_alert_at"])
        sent += 1
    return sent


def send_digest(now=None):
    """The weekly summary: what is closed now and what changed in the past seven days."""
    if not can_send():
        return 0
    now = now or timezone.now()
    week_ago = now - timedelta(days=7)
    recalls = list(Recall.objects.filter(active=True))
    sent = 0
    for sub in Subscriber.objects.filter(confirmed_at__isnull=False, unsubscribed_at__isnull=True):
        parts = []
        for state in sub.state_list:
            source = SOURCES.get(state)
            if not source:
                continue
            run = FetchRun.objects.filter(state=state, ok=True).first()
            closed = list(Area.objects.filter(state=state, status=Area.CLOSED).order_by("name"))
            changes = StatusChange.objects.filter(area__state=state, detected_at__gte=week_ago).count()
            head = f"{source.name}: {len(closed)} closed"
            head += f", {changes} change{'s' if changes != 1 else ''} this week" if changes else ", no changes this week"
            if run:
                head += f" (checked {_local(run.finished_at)})"
            lines = [f"- {a.name}{': ' + a.detail if a.detail else ''}" for a in closed[:40]]
            if len(closed) > 40:
                lines.append(f"- and {len(closed) - 40} more: {_url('watch:state', state)}")
            parts.append(head + "\n" + "\n".join(lines) + f"\nSource: {source.agency}, {source.page}")
        if recalls:
            parts.append("Recalls and advisories in force:\n" + "\n".join(_recall_lines(recalls)))
        body = "This week's shellfish harvest closures\n\n" + "\n\n".join(parts) + "\n" + _footer(sub)
        try:
            _send(sub, f"Shellfish closures this week ({timezone.localtime(now):%b %d})", body)
        except Exception:
            logger.exception("Digest to %s failed", sub.email)
            continue
        sub.last_digest_at = now
        sub.save(update_fields=["last_digest_at"])
        sent += 1
    return sent
