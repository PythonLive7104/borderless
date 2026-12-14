"""Sending the weekly report. Kept apart from weekly_report.py so building and
rendering stay free of any mail or database-write side effects."""
import logging

from django.conf import settings
from django.core.mail import EmailMultiAlternatives

from apps.staff.mailer import render_email
from . import weekly_report as wr

log = logging.getLogger("analytics.weekly_report")


def send_to(user, report) -> bool:
    pref = wr.MONTHLY_PREF_KEY if report.get("unit") == "month" else wr.PREF_KEY
    """Send one branded multipart report. Never raises: one bad address must not
    stop the rest of the batch."""
    try:
        subject, body = wr.render(report, user)
        html, text = render_email(subject, body)
        msg = EmailMultiAlternatives(subject, text, settings.DEFAULT_FROM_EMAIL, [user.email])
        msg.attach_alternative(html, "text/html")
        # One-click unsubscribe (RFC 8058), which Gmail and Yahoo now expect from
        # senders of recurring mail.
        url = wr.unsubscribe_url(user, pref)
        msg.extra_headers["List-Unsubscribe"] = f"<{url}>, <mailto:{settings.DEFAULT_FROM_EMAIL}?subject=unsubscribe>"
        msg.extra_headers["List-Unsubscribe-Post"] = "List-Unsubscribe=One-Click"
        msg.send(fail_silently=False)
        return True
    except Exception:
        log.exception("weekly report to %s failed", getattr(user, "email", "?"))
        return False
