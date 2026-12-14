"""Public contact endpoint.

The form on the marketing site promises a reply within one business day, so
this saves the message first and notifies second: a mail failure must never be
the reason an enquiry disappears.
"""
from django.conf import settings
from rest_framework import permissions, views
from rest_framework.response import Response

from .models import ContactMessage

RL_LIMIT = 5       # submissions
RL_WINDOW = 3600   # per hour, per IP


def _client_ip(request):
    xff = request.META.get("HTTP_X_FORWARDED_FOR", "")
    if xff:
        return xff.split(",")[0].strip()
    return request.META.get("REMOTE_ADDR", "") or ""


def _rate_limited(ip) -> bool:
    if not ip:
        return False
    try:
        from apps.intelligence.service import _r
        r = _r()
        key = f"contact:rl:{ip}"
        n = r.incr(key)
        if n == 1:
            r.expire(key, RL_WINDOW)
        return n > RL_LIMIT
    except Exception:
        return False  # never turn away a real enquiry over a Redis hiccup


class ContactView(views.APIView):
    permission_classes = [permissions.AllowAny]
    authentication_classes = []

    def post(self, request):
        ip = _client_ip(request)
        if _rate_limited(ip):
            return Response(
                {"ok": False, "error": "That's a lot of messages — please email us directly "
                                       "so nothing gets lost."},
                status=429)

        name = (request.data.get("name") or "").strip()
        email = (request.data.get("email") or "").strip().lower()
        message = (request.data.get("message") or "").strip()
        if not name or not message:
            return Response({"ok": False, "error": "Tell us your name and how we can help."},
                            status=400)
        try:
            from django.core.validators import validate_email
            validate_email(email)
        except Exception:
            return Response({"ok": False, "error": "Enter a valid email address."}, status=400)

        msg = ContactMessage.objects.create(
            name=name[:120], email=email, company=(request.data.get("company") or "").strip()[:160],
            message=message[:5000], ip=ip or None)
        _notify(msg)
        return Response({"ok": True})


def _notify(msg):
    """Email the team. Best effort — the row is already saved."""
    from django.core.mail import EmailMessage

    to = getattr(settings, "SUPPORT_EMAIL", "") or settings.DEFAULT_FROM_EMAIL
    body = (f"From: {msg.name} <{msg.email}>\n"
            f"Company: {msg.company or '—'}\n"
            f"IP: {msg.ip or '—'}\n\n{msg.message}\n")
    try:
        EmailMessage(
            f"Contact form: {msg.name}", body, settings.DEFAULT_FROM_EMAIL, [to],
            # So hitting reply in the inbox answers the prospect, not ourselves.
            reply_to=[msg.email],
        ).send(fail_silently=True)
    except Exception:
        pass


FEEDBACK_PER_DAY = 10     # per signed-in user: generous for a person, tight for a script


class FeedbackView(views.APIView):
    """POST — a signed-in user sends product feedback from the dashboard."""
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request):
        from datetime import timedelta

        from django.utils import timezone

        from apps.organizations.models import OrganizationMember

        from .models import Feedback

        d = request.data
        category = str(d.get("category") or Feedback.Category.OTHER)
        if category not in Feedback.Category.values:
            return Response({"ok": False, "error": "Choose what your feedback is about."}, status=400)
        message = str(d.get("message") or "").strip()[:2000]
        rating = d.get("rating")
        try:
            rating = int(rating) if rating not in (None, "") else None
        except (TypeError, ValueError):
            rating = None
        if rating is not None and not 1 <= rating <= 5:
            return Response({"ok": False, "error": "The rating must be between 1 and 5."}, status=400)
        if not message and rating is None:
            return Response({"ok": False, "error": "Add a rating or a few words."}, status=400)

        recent = Feedback.objects.filter(
            user=request.user, created_at__gte=timezone.now() - timedelta(days=1)).count()
        if recent >= FEEDBACK_PER_DAY:
            return Response({"ok": False, "error": "Thanks, you've sent a lot today. Please try again tomorrow."},
                            status=429)

        # Only attach a workspace the sender really belongs to.
        org_id = d.get("organization")
        org = None
        if org_id:
            m = OrganizationMember.objects.filter(user=request.user, organization_id=org_id).first()
            org = m.organization if m else None
        page = str(d.get("page") or "").split("?")[0].split("#")[0][:200]
        if not page.startswith("/"):
            page = ""

        fb = Feedback.objects.create(user=request.user, organization=org, category=category,
                                     rating=rating, message=message, page=page)
        notify_feedback(fb)
        return Response({"ok": True}, status=201)


def notify_feedback(fb) -> None:
    """Tell the operator new feedback arrived. Never raises: a mail problem must
    not fail the user's submission. Goes to FEEDBACK_NOTIFY_EMAIL, else the
    partner/abuse inbox; silent when none is configured."""
    import logging

    from django.conf import settings

    to = (getattr(settings, "FEEDBACK_NOTIFY_EMAIL", "") or getattr(settings, "PARTNER_NOTIFY_EMAIL", "")
          or getattr(settings, "ABUSE_NOTIFY_EMAIL", ""))
    if not to:
        return
    try:
        from django.core.mail import send_mail
        low = fb.rating is not None and fb.rating <= 2
        tag = " (low rating)" if low else ""
        stars = f"{fb.rating}/5" if fb.rating is not None else "not given"
        send_mail(
            f"[feedback{tag}] {fb.get_category_display()}",
            (f"From:      {fb.user.email}\n"
             f"Workspace: {fb.organization.name if fb.organization else '-'}\n"
             f"Category:  {fb.get_category_display()}\n"
             f"Rating:    {stars}\n"
             f"Page:      {fb.page or '-'}\n\n"
             f"{fb.message or '(no message)'}\n\n"
             f"Review: {settings.FRONTEND_URL.rstrip('/')}/admin/support/feedback/{fb.pk}/change/"),
            settings.DEFAULT_FROM_EMAIL, [to], fail_silently=True)
    except Exception:  # pragma: no cover - defensive
        logging.getLogger(__name__).exception("could not send feedback alert")
