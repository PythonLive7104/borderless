"""The weekly protection report: what TryNoBot did for a workspace this week.

Retention lives or dies on whether a customer can SEE the product working when
nothing is on fire. This turns a week of scored traffic into one email.

Honesty rules, same as savings.py, because this is the page customers screenshot:
  * Verified crawlers are held out of quality, exactly as the dashboard does, so
    the email never disagrees with the Overview page.
  * "Flagged" means we scored it as not-human. It is never called "fraud".
  * Dollar figures are ESTIMATES (invalid paid clicks x the customer's own CPC),
    labelled as such, and never described as money saved or recovered.
  * On a monitor-only site, "would have blocked" is reported as exactly that;
    nothing is claimed as blocked.
  * No traffic in the week means no email, rather than a report of zeros.
"""
from datetime import datetime, timedelta, timezone as dt_tz
from decimal import Decimal

from django.conf import settings
from django.core import signing
from django.db.models import Count, Q

from .savings import INVALID_CLASSES

SALT = "reports.unsubscribe"
TOKEN_KEY = "t"
PREF_KEY = "weekly_report"
MONTHLY_PREF_KEY = "monthly_report"


def week_window(now=None):
    """The last 7 full UTC days: [start, end), end = today 00:00 UTC."""
    now = now or datetime.now(dt_tz.utc)
    end = now.replace(hour=0, minute=0, second=0, microsecond=0)
    return end - timedelta(days=7), end


PERIOD_ON_PERIOD = {"week": "week on week", "month": "month on month"}
LAST_PERIOD_START = {"week": "last week", "month": "last month"}
THIS_PERIOD = {"week": "this week", "month": "this month"}


def month_window(now=None):
    """The last full calendar month in UTC: [first of that month, first of this month)."""
    now = now or datetime.now(dt_tz.utc)
    end = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    start = (end - timedelta(days=1)).replace(day=1)
    return start, end


def _prev_month_start(start):
    return (start - timedelta(days=1)).replace(day=1)


def _front() -> str:
    return getattr(settings, "FRONTEND_URL", "https://trynobot.com").rstrip("/")


def _totals(events):
    crawler_q = Q(signals__contains=["verified_crawler"])
    scored = events.exclude(crawler_q)
    n = scored.count()
    human = scored.filter(classification="human").count()
    return {
        "events": n,
        "visitors": scored.values("visitor").distinct().count(),
        "human": human,
        "flagged": n - human,
        "quality": round(human / n, 4) if n else None,
        "blocked": scored.filter(action="block").count(),
        "redirected": scored.filter(action="redirect").count(),
        "would_have_acted": scored.exclude(would_action="").count(),
    }


def _top(events, field, limit=5, min_events=1):
    """Where the flagged traffic comes from, with each group's flagged share."""
    crawler_q = Q(signals__contains=["verified_crawler"])
    rows = (events.exclude(crawler_q).exclude(**{field: ""}).values(field)
            .annotate(total=Count("id"), flagged=Count("id", filter=~Q(classification="human")))
            .filter(flagged__gt=0, total__gte=min_events).order_by("-flagged")[:limit])
    return [{"key": r[field], "total": r["total"], "flagged": r["flagged"],
             "share": round(r["flagged"] / r["total"], 4)} for r in rows]


def build_report(organization_id, start=None, end=None, unit="week") -> dict:
    """unit="week" compares with the 7 days before; unit="month" with the
    previous calendar month and adds a week-by-week trend inside the month."""
    from apps.organizations.models import Organization
    from apps.traffic.models import TrafficEvent
    from apps.websites.models import Website

    if start is None or end is None:
        start, end = week_window()
    prev_start = _prev_month_start(start) if unit == "month" else start - (end - start)

    org = Organization.objects.get(pk=organization_id)
    sites = list(Website.objects.filter(organization_id=organization_id, is_system=False))
    ids = [s.id for s in sites]
    base = TrafficEvent.objects.filter(website_id__in=ids)
    cur = base.filter(created_at__gte=start, created_at__lt=end)
    prev = base.filter(created_at__gte=prev_start, created_at__lt=start)

    t, p = _totals(cur), _totals(prev)

    # Estimated exposure: invalid PAID clicks x the workspace's own CPC.
    paid = cur.filter(session__is_paid_click=True).exclude(is_reviewer=True)
    invalid_paid = (paid.filter(classification__in=INVALID_CLASSES)
                    .values("session").distinct().count())
    cpc = org.avg_cpc
    exposure = float((Decimal(invalid_paid) * cpc).quantize(Decimal("0.01"))) if cpc is not None else None

    sources = _top(cur, "session__utm_source", min_events=5)
    campaigns = _top(cur, "session__utm_campaign", min_events=5)
    countries = _top(cur, "country", min_events=5)

    trend = []
    if unit == "month":
        cursor = start
        while cursor < end:
            nxt = min(cursor + timedelta(days=7), end)
            w = _totals(base.filter(created_at__gte=cursor, created_at__lt=nxt))
            trend.append({"start": cursor.date().isoformat(), "events": w["events"],
                          "flagged": w["flagged"], "quality": w["quality"]})
            cursor = nxt

    monitor_sites = [s for s in sites if s.protection_mode == "monitor"]
    recs = []
    if t["would_have_acted"] and monitor_sites:
        recs.append(f"{len(monitor_sites)} site(s) are in monitor-only mode and would have blocked or "
                    f"redirected {t['would_have_acted']:,} visitors. Review them in the Click Log; if they "
                    "look right, switch the site to Protect.")
    if t["quality"] is not None and p["quality"] is not None and t["quality"] <= p["quality"] - 0.10:
        recs.append(f"Traffic quality fell from {p['quality']:.0%} to {t['quality']:.0%} {PERIOD_ON_PERIOD[unit]}. "
                    f"Check whether a new campaign or source started {LAST_PERIOD_START[unit]}.")
    worst = next((s for s in sources if s["flagged"] >= 20 and s["share"] >= 0.4), None)
    if worst:
        recs.append(f"{worst['share']:.0%} of visits from “{worst['key']}” were flagged "
                    f"({worst['flagged']:,} of {worst['total']:,}). Compare its conversion rate with your "
                    "other sources before spending more on it.")
    if invalid_paid and cpc is None:
        recs.append("Set your average cost per click in Settings to see an estimated dollar exposure.")
    if not recs:
        recs.append(f"Nothing needs your attention {THIS_PERIOD[unit]}. We will keep scoring every visit.")

    return {
        "organization": {"id": org.id, "name": org.name},
        "period": {"start": start.isoformat(), "end": end.isoformat()},
        "unit": unit, "trend": trend,
        "has_traffic": t["events"] > 0,
        "this_week": t, "last_week": p,
        "invalid_paid_clicks": invalid_paid,
        "avg_cpc": float(cpc) if cpc is not None else None,
        "estimated_exposure": exposure,
        "top_sources": sources, "top_campaigns": campaigns, "top_countries": countries,
        "sites": len(sites), "monitor_sites": len(monitor_sites),
        "recommendations": recs,
    }


# ---- unsubscribe --------------------------------------------------------

#: Preferences an unsubscribe link may switch off. A whitelist, so a token can
#: never be made to flip some other setting.
UNSUBSCRIBABLE = ("weekly_report", "monthly_report", "high_risk")


def make_token(user, pref=PREF_KEY) -> str:
    return signing.dumps({"u": user.pk, "p": pref}, salt=SALT)


def _load(token: str):
    try:
        return signing.loads(token, salt=SALT)
    except signing.BadSignature:
        return None


def read_token(token: str):
    """User id, or None. No max_age: a stale opt-out link must still work."""
    data = _load(token)
    return data.get("u") if data else None


def read_pref(token: str) -> str:
    """Which preference the link switches off. Links sent before alerts existed
    carry none and meant the weekly report."""
    p = (_load(token) or {}).get("p", PREF_KEY)
    return p if p in UNSUBSCRIBABLE else PREF_KEY


def unsubscribe_url(user, pref=PREF_KEY) -> str:
    return f"{_front()}/api/v1/reports/unsubscribe/?{TOKEN_KEY}={make_token(user, pref)}"


def wants_report(user, pref=PREF_KEY) -> bool:
    """Default ON; the master email switch and the report's own switch both opt out."""
    prefs = user.notification_prefs or {}
    return bool(user.is_active) and prefs.get("email", True) is not False \
        and prefs.get(pref, True) is not False


# ---- the email ----------------------------------------------------------

def _delta(cur, prev, pct=False, vs="last week"):
    if cur is None or prev is None:
        return ""
    d = cur - prev
    if abs(d) < (0.005 if pct else 0.5):
        return '<span style="color:#64748b;">no change</span>'
    up = d > 0
    txt = f"{abs(d) * 100:.0f} pts" if pct else f"{abs(d):,.0f}"
    return f'<span style="color:#64748b;">{"▲" if up else "▼"} {txt} vs {vs}</span>'


def _tile(label, value, sub=""):
    return (f'<td style="width:33%;padding:6px;"><div style="background:#f8fafc;border:1px solid #e2e8f0;'
            f'border-radius:12px;padding:14px 12px;text-align:center;">'
            f'<div style="font-size:24px;font-weight:800;color:#0f172a;">{value}</div>'
            f'<div style="font-size:12px;color:#475569;margin-top:2px;">{label}</div>'
            f'<div style="font-size:11px;margin-top:4px;">{sub}</div></div></td>')


def render(report: dict, user=None):
    """(subject, body_html) for one recipient."""
    from django.utils.html import escape
    t, p = report["this_week"], report["last_week"]
    unit = report.get("unit", "week")
    month = unit == "month"
    vs = LAST_PERIOD_START[unit]
    org = escape(report["organization"]["name"])
    q = t["quality"]
    quality = f"{q:.0%}" if q is not None else "–"
    start = datetime.fromisoformat(report["period"]["start"])
    end = datetime.fromisoformat(report["period"]["end"]) - timedelta(days=1)
    span = f"{start:%B %Y}" if month else f"{start:%d %b} – {end:%d %b %Y}"

    subject = (f"{report['organization']['name']}: {quality} of {THIS_PERIOD[unit].replace('this', 'last') if month else 'this week'}'s "
               f"traffic was clean, {t['flagged']:,} visits flagged")

    tiles = (f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0"><tr>'
             + _tile("Visits analysed", f"{t['events']:,}", _delta(t["events"], p["events"], vs=vs))
             + _tile("Traffic quality", quality, _delta(q, p["quality"], pct=True, vs=vs))
             + _tile("Flagged", f"{t['flagged']:,}", _delta(t["flagged"], p["flagged"], vs=vs))
             + '</tr></table>')

    actions = ""
    if t["blocked"] or t["redirected"]:
        actions += f"<li><b>{t['blocked']:,}</b> visits blocked and <b>{t['redirected']:,}</b> redirected by your rules.</li>"
    if t["would_have_acted"]:
        actions += (f"<li><b>{t['would_have_acted']:,}</b> visits <i>would have been</i> blocked or redirected on "
                    "monitor-only sites. Nobody was turned away.</li>")
    if not actions:
        actions = "<li>Your rules did not need to block or redirect anyone {'last month' if month else 'this week'}.</li>"

    def table(title, rows):
        if not rows:
            return ""
        body = "".join(
            f'<tr><td style="padding:6px 8px;border-top:1px solid #e2e8f0;">{escape(str(r["key"]))}</td>'
            f'<td style="padding:6px 8px;border-top:1px solid #e2e8f0;text-align:right;">{r["flagged"]:,} / {r["total"]:,}</td>'
            f'<td style="padding:6px 8px;border-top:1px solid #e2e8f0;text-align:right;'
            f'{"color:#dc2626;font-weight:700;" if r["share"] >= 0.4 else ""}">{r["share"]:.0%}</td></tr>' for r in rows)
        return (f'<h3 style="margin:22px 0 6px;font-size:14px;color:#0f172a;">{title}</h3>'
                f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="font-size:13px;">'
                f'<tr style="color:#64748b;font-size:11px;"><td style="padding:4px 8px;">Name</td>'
                f'<td style="padding:4px 8px;text-align:right;">Flagged / visits</td>'
                f'<td style="padding:4px 8px;text-align:right;">Share</td></tr>{body}</table>')

    trend = ""
    if month and report.get("trend") and any(w["events"] for w in report["trend"]):
        rows = "".join(
            f'<tr><td style="padding:6px 8px;border-top:1px solid #e2e8f0;">Week of {datetime.fromisoformat(w["start"]):%d %b}</td>'
            f'<td style="padding:6px 8px;border-top:1px solid #e2e8f0;text-align:right;">{w["events"]:,}</td>'
            f'<td style="padding:6px 8px;border-top:1px solid #e2e8f0;text-align:right;">{w["flagged"]:,}</td>'
            f'<td style="padding:6px 8px;border-top:1px solid #e2e8f0;text-align:right;">'
            f'{"–" if w["quality"] is None else format(w["quality"], ".0%")}</td></tr>' for w in report["trend"])
        trend = ('<h3 style="margin:22px 0 6px;font-size:14px;color:#0f172a;">Week by week</h3>'
                 '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="font-size:13px;">'
                 '<tr style="color:#64748b;font-size:11px;"><td style="padding:4px 8px;">Week</td>'
                 '<td style="padding:4px 8px;text-align:right;">Visits</td>'
                 '<td style="padding:4px 8px;text-align:right;">Flagged</td>'
                 f'<td style="padding:4px 8px;text-align:right;">Quality</td></tr>{rows}</table>')

    exposure = ""
    if report["estimated_exposure"] is not None and report["invalid_paid_clicks"]:
        exposure = (f'<p style="margin:18px 0 0;padding:12px 14px;background:#fffbeb;border-radius:12px;color:#92400e;font-size:13px;">'
                    f'<b>Estimated exposure: ${report["estimated_exposure"]:,.2f}</b> '
                    f'({report["invalid_paid_clicks"]:,} flagged paid clicks &times; your ${report["avg_cpc"]:.2f} average CPC). '
                    f'This is an estimate of spend that went to traffic we scored as not human, not a verified loss and not money recovered.</p>')

    recs = "".join(f"<li style=\"margin:4px 0;\">{escape(r)}</li>" for r in report["recommendations"])
    front = _front()
    btn = (f'<table role="presentation" cellpadding="0" cellspacing="0" style="margin:24px 0 8px;"><tr>'
           f'<td style="background:#2563eb;border-radius:999px;"><a href="{front}/dashboard" '
           f'style="display:inline-block;padding:13px 28px;color:#fff;font-weight:700;font-size:15px;text-decoration:none;">'
           f'Open your dashboard</a></td></tr></table>')
    pref = MONTHLY_PREF_KEY if month else PREF_KEY
    unsub = unsubscribe_url(user, pref) if user is not None else f"{front}/dashboard/settings"

    body = (f'<h2 style="margin:0 0 4px;font-size:20px;">Your {'monthly' if month else 'weekly'} traffic report</h2>'
            f'<p style="margin:0 0 16px;color:#64748b;font-size:13px;">{org} &middot; {span}</p>'
            + tiles +
            f'<p style="margin:14px 0 4px;font-size:13px;color:#475569;">&ldquo;Flagged&rdquo; means we scored a visit as '
            f'not human. It is a reason to look, not proof of fraud. Verified search crawlers are not counted.</p>'
            f'<ul style="margin:12px 0 0;padding-left:20px;font-size:14px;">{actions}</ul>'
            + trend
            + exposure
            + table("Sources with the most flagged visits", report["top_sources"])
            + table("Campaigns with the most flagged visits", report["top_campaigns"])
            + table("Countries with the most flagged visits", report["top_countries"])
            + f'<h3 style="margin:22px 0 6px;font-size:14px;">What to do next</h3><ul style="margin:0;padding-left:20px;font-size:14px;">{recs}</ul>'
            + btn
            + f'<p style="margin:16px 0 0;font-size:12px;color:#64748b;">{'You get this on the first of each month.' if month else 'You get this every Monday.'} '
              f'<a href="{unsub}" style="color:#2563eb;">Stop the {'monthly' if month else 'weekly'} report</a> or change it any time in Settings &rarr; Notifications.</p>')
    return subject, body
