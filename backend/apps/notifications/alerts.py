"""Spike alerts: tell a workspace when its traffic suddenly gets worse.

Three things are detected, each deliberately conservative, because an alert that
cries wolf teaches people to ignore the real one:

  suspicious_spike  flagged visits in the last hour are both high in absolute
                    terms and well above this workspace's own recent norm.
  quality_drop      the last 24 hours are clearly less human than the previous
                    week. Needs enough traffic on both sides to mean anything.
  high_risk_ip      one address produced many flagged visits in the last hour.

Wording matters as much as thresholds. An alert says traffic was FLAGGED, and
that it is worth a look; it never says fraud was committed, and a shared IP
(office, school, mobile carrier) is called out as a reason to check before
blocking. Verified crawlers are excluded, as on the dashboard.

Where it goes: always into the workspace's in-app feed, and by email to members
who have not turned alerts off, no more often than each person's frequency
setting allows.
"""
import logging
from datetime import timedelta

from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from django.db.models import Count, Q
from django.utils import timezone
from django.utils.html import escape

from apps.analytics import weekly_report as wr
from .models import AlertEmail, TrafficAlert

log = logging.getLogger("notifications.alerts")

# Thresholds. Module constants so tests and tuning have one place to look.
SPIKE_MIN_FLAGGED = 20          # flagged visits in the hour, at minimum
SPIKE_MIN_SHARE = 0.30          # and at least this share of the hour's visits
SPIKE_MULTIPLE = 3.0            # and at least this many times the hourly norm
QUALITY_MIN_DROP = 0.15         # 15 points
QUALITY_MIN_NOW = 200           # visits in the last 24h
QUALITY_MIN_BASE = 500          # visits in the baseline week
IP_MIN_FLAGGED = 30             # flagged visits from one address in the hour
IP_MAX_LISTED = 3

COOLDOWN = {TrafficAlert.SPIKE: timedelta(hours=6),
            TrafficAlert.QUALITY: timedelta(hours=24),
            TrafficAlert.IP: timedelta(hours=24)}
#: Minimum gap between alert emails to one person for one workspace.
FREQUENCY_GAP = {"immediate": timedelta(hours=1), "daily": timedelta(hours=24)}
PREF_KEY = "high_risk"


def _flagged_q():
    return ~Q(classification="human") & ~Q(classification="")


def _events(org_id):
    from apps.traffic.models import TrafficEvent
    from apps.websites.models import Website
    ids = Website.objects.filter(organization_id=org_id, is_system=False).values_list("id", flat=True)
    return TrafficEvent.objects.filter(website_id__in=list(ids)).exclude(
        signals__contains=["verified_crawler"])


def detect(org_id, now=None):
    """Anomalies for one workspace right now, as dicts. Pure: no writes, no mail."""
    now = now or timezone.now()
    ev = _events(org_id)
    hour = ev.filter(created_at__gte=now - timedelta(hours=1), created_at__lte=now)
    found = []

    n = hour.count()
    flagged = hour.filter(_flagged_q()).count()
    if n and flagged >= SPIKE_MIN_FLAGGED and flagged / n >= SPIKE_MIN_SHARE:
        base = ev.filter(created_at__gte=now - timedelta(days=7, hours=1),
                         created_at__lt=now - timedelta(hours=1)).filter(_flagged_q()).count()
        hourly_norm = base / 168
        if flagged >= SPIKE_MULTIPLE * hourly_norm:
            srcs = (hour.filter(_flagged_q()).exclude(session__utm_source="")
                    .values("session__utm_source").annotate(c=Count("id")).order_by("-c")[:3])
            found.append({
                "kind": TrafficAlert.SPIKE, "key": "",
                "title": "Suspicious traffic spike",
                "message": (f"{flagged:,} of {n:,} visits in the last hour were flagged "
                            f"({flagged / n:.0%}), against "
                            + ("under 1 an hour" if hourly_norm < 1 else f"about {hourly_norm:.0f} an hour")
                            + " normally."),
                "details": {"flagged": flagged, "visits": n, "hourly_norm": round(hourly_norm, 1),
                            "sources": [{"source": s["session__utm_source"], "flagged": s["c"]} for s in srcs]},
            })

    day = ev.filter(created_at__gte=now - timedelta(hours=24), created_at__lte=now)
    dn = day.count()
    if dn >= QUALITY_MIN_NOW:
        base_qs = ev.filter(created_at__gte=now - timedelta(days=8), created_at__lt=now - timedelta(hours=24))
        bn = base_qs.count()
        if bn >= QUALITY_MIN_BASE:
            q_now = day.filter(classification="human").count() / dn
            q_base = base_qs.filter(classification="human").count() / bn
            if q_now <= q_base - QUALITY_MIN_DROP:
                found.append({
                    "kind": TrafficAlert.QUALITY, "key": "",
                    "title": "Traffic quality dropped",
                    "message": (f"Only {q_now:.0%} of the last 24 hours' visits looked human, down from "
                                f"{q_base:.0%} over the previous week."),
                    "details": {"quality_now": round(q_now, 4), "quality_before": round(q_base, 4), "visits": dn},
                })

    ips = (hour.filter(_flagged_q()).exclude(ip=None).values("ip").annotate(c=Count("id"))
           .filter(c__gte=IP_MIN_FLAGGED).order_by("-c")[:IP_MAX_LISTED])
    for r in ips:
        found.append({
            "kind": TrafficAlert.IP, "key": str(r["ip"]),
            "title": f"High-risk activity from {r['ip']}",
            "message": (f"{r['ip']} produced {r['c']:,} flagged visits in the last hour. Check it is not an "
                        "office, school or mobile carrier sharing one address before you block it."),
            "details": {"ip": str(r["ip"]), "flagged": r["c"]},
        })
    return found


def _in_cooldown(org_id, a, now):
    return TrafficAlert.objects.filter(
        organization_id=org_id, kind=a["kind"], key=a["key"],
        created_at__gte=now - COOLDOWN[a["kind"]]).exists()


def wants_alerts(user) -> bool:
    prefs = user.notification_prefs or {}
    return bool(user.is_active) and prefs.get("email", True) is not False \
        and prefs.get(PREF_KEY, True) is not False


def _gap(user):
    freq = (user.notification_prefs or {}).get("alert_frequency", "immediate")
    return FREQUENCY_GAP.get(freq, FREQUENCY_GAP["immediate"])


def render(org, alerts, user):
    """(subject, body_html) for one recipient: all of a run's new alerts in one email."""
    front = getattr(settings, "FRONTEND_URL", "https://trynobot.com").rstrip("/")
    subject = (f"{org.name}: {alerts[0].title}" if len(alerts) == 1
               else f"{org.name}: {len(alerts)} traffic alerts")
    items = "".join(
        f'<div style="border-left:4px solid #ea580c;background:#fff7ed;padding:10px 14px;margin:12px 0;border-radius:6px;">'
        f'<b>{escape(a.title)}</b><br><span style="color:#475569;font-size:14px;">{escape(a.message)}</span></div>'
        for a in alerts)
    unsub = wr.unsubscribe_url(user, PREF_KEY)
    body = (f'<h2 style="margin:0 0 4px;font-size:20px;">Unusual traffic on {escape(org.name)}</h2>'
            f'<p style="margin:0 0 8px;color:#64748b;font-size:13px;">We flag visits that look automated or low quality. '
            f'A flag means worth a look, not proof of fraud.</p>{items}'
            f'<table role="presentation" cellpadding="0" cellspacing="0" style="margin:20px 0 8px;"><tr>'
            f'<td style="background:#2563eb;border-radius:999px;"><a href="{front}/dashboard/visitors" '
            f'style="display:inline-block;padding:13px 28px;color:#fff;font-weight:700;font-size:15px;text-decoration:none;">'
            f'Review flagged visitors</a></td></tr></table>'
            f'<p style="margin:14px 0 0;font-size:12px;color:#64748b;">We limit these emails. '
            f'<a href="{front}/dashboard/settings?tab=notifications" style="color:#2563eb;">Change how often</a> or '
            f'<a href="{unsub}" style="color:#2563eb;">turn alert emails off</a>.</p>')
    return subject, body


def _email(org, alerts, user) -> bool:
    from apps.staff.mailer import render_email
    try:
        subject, body = render(org, alerts, user)
        html, text = render_email(subject, body)
        msg = EmailMultiAlternatives(subject, text, settings.DEFAULT_FROM_EMAIL, [user.email])
        msg.attach_alternative(html, "text/html")
        url = wr.unsubscribe_url(user, PREF_KEY)
        msg.extra_headers["List-Unsubscribe"] = f"<{url}>, <mailto:{settings.DEFAULT_FROM_EMAIL}?subject=unsubscribe>"
        msg.extra_headers["List-Unsubscribe-Post"] = "List-Unsubscribe=One-Click"
        msg.send(fail_silently=False)
        return True
    except Exception:
        log.exception("alert email to %s failed", getattr(user, "email", "?"))
        return False


def process_org(org, now=None, dry_run=False):
    """Detect, de-duplicate, record, and notify for one workspace.
    Returns (new_alerts, emails_sent)."""
    from apps.notifications.system import notify_workspace
    from apps.organizations.models import OrganizationMember
    now = now or timezone.now()
    fresh = [a for a in detect(org.id, now) if not _in_cooldown(org.id, a, now)]
    if not fresh or dry_run:
        return fresh, 0
    rows = [TrafficAlert.objects.create(organization=org, **a) for a in fresh]
    for r in rows:
        notify_workspace(org, r.title, r.message)
    sent = 0
    for m in OrganizationMember.objects.filter(organization=org).select_related("user"):
        u = m.user
        if not wants_alerts(u):
            continue
        if AlertEmail.objects.filter(user=u, organization=org, sent_at__gte=now - _gap(u)).exists():
            continue
        if _email(org, rows, u):
            AlertEmail.objects.create(organization=org, user=u)
            sent += 1
    return rows, sent
