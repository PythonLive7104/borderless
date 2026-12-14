from django.contrib.auth import get_user_model
from datetime import timedelta
from django.db.models import Count
from django.utils import timezone
from rest_framework import views
from rest_framework.permissions import IsAdminUser
from rest_framework.response import Response

from apps.organizations.models import Organization, OrganizationMember
from apps.websites.models import Website
from apps.campaigns.models import Campaign
from apps.traffic.models import TrafficEvent, Conversion
from apps.billing.models import Subscription, Plan
from apps.integrations.models import APIKey

User = get_user_model()


class AdminOverviewView(views.APIView):
    """Business metrics for a period (?days=7|30|90|365). ?export=csv downloads them.

    Definitions live in apps.staff.metrics; read them before quoting a number.
    The legacy keys (mrr, active_subscriptions, ...) are kept so nothing that
    read them breaks, but they now carry the CORRECT figures."""
    permission_classes = [IsAdminUser]

    def get(self, request):
        from django.http import HttpResponse

        from . import metrics
        m = metrics.build(metrics.clamp_days(request.query_params.get("days")))
        if request.query_params.get("export") == "csv":
            import csv
            resp = HttpResponse(content_type="text/csv")
            resp["Content-Disposition"] = f'attachment; filename="trynobot-metrics-{m["days"]}d.csv"'
            w = csv.writer(resp)
            w.writerow(["metric", "value"])
            w.writerows(metrics.to_rows(m))
            return resp
        m["mrr"] = m["paying"]["mrr"]
        m["active_subscriptions"] = m["paying"]["customers"]
        m["subscriptions_by_plan"] = m["paying"]["by_plan"]
        return Response(m)


class AdminUsersView(views.APIView):
    permission_classes = [IsAdminUser]

    def get(self, request):
        users = User.objects.annotate(orgs=Count("memberships")).order_by("-date_joined")[:200]
        return Response([{
            "id": u.id, "email": u.email, "name": f"{u.first_name} {u.last_name}".strip(),
            "is_verified": u.is_verified, "is_staff": u.is_staff,
            "orgs": u.orgs, "date_joined": u.date_joined,
            # Which ad, campaign or channel produced this signup. Shown in the
            # staff user list so paid acquisition can be judged against the
            # accounts it actually produced rather than against raw signups.
            "source": u.acquisition_source, "paid": u.is_paid_acquisition,
        } for u in users])


class AdminOrgsView(views.APIView):
    permission_classes = [IsAdminUser]

    def get(self, request):
        orgs = (Organization.objects.select_related("owner")
                .annotate(member_count=Count("members", distinct=True), site_count=Count("websites", distinct=True))
                .order_by("-created_at")[:200])
        subs = {s.organization_id: s for s in Subscription.objects.select_related("plan")}
        out = []
        for o in orgs:
            sub = subs.get(o.id)
            out.append({
                "id": o.id, "name": o.name, "owner": o.owner.email,
                "members": o.member_count, "websites": o.site_count,
                "plan": sub.plan.name if sub else "—", "status": sub.status if sub else "—",
                "created_at": o.created_at,
            })
        return Response(out)


class AdminSubscriptionsView(views.APIView):
    permission_classes = [IsAdminUser]

    def get(self, request):
        subs = (Subscription.objects
                .select_related("plan", "organization", "organization__owner")
                .order_by("-created_at")[:300])
        out = []
        for s in subs:
            access = s.access_state()
            out.append({
                "id": s.id,
                "organization_id": s.organization_id,
                "organization": s.organization.name,
                "owner": s.organization.owner.email if s.organization.owner else "—",
                "plan": s.plan.name, "price": s.plan.price,
                "status": s.status,
                "locked": access["locked"], "reason": access["reason"],
                "trial_end": s.trial_end,
                "created_at": s.created_at,
            })
        return Response(out)


class AdminFraudAlertsView(views.APIView):
    permission_classes = [IsAdminUser]

    def get(self, request):
        qs = (TrafficEvent.objects.filter(classification__in=["bot", "fraud"])
              .select_related("website", "website__organization", "visitor")
              .order_by("-created_at")[:200])
        out = []
        for e in qs:
            out.append({
                "id": e.id,
                "organization": e.website.organization.name,
                "website": e.website.name,
                "visitor": e.visitor.visitor_id,
                "ip": e.ip or "", "country": e.country or "",
                "classification": e.classification, "risk_score": e.risk_score,
                "action": e.action, "signals": e.signals,
                "created_at": e.created_at,
            })
        return Response(out)


class AdminGrantPlanView(views.APIView):
    """Staff can put any workspace on any plan (active), bypassing payment."""
    permission_classes = [IsAdminUser]

    def post(self, request):
        from apps.billing.views import _get_subscription, _activate
        org_id = request.data.get("organization")
        plan = Plan.objects.filter(slug=request.data.get("plan")).first()
        if not org_id or not plan:
            return Response({"detail": "organization and a valid plan are required."}, status=400)
        sub = _get_subscription(org_id)
        if not sub:
            return Response({"detail": "Workspace not found."}, status=404)
        _activate(sub, plan)
        return Response({"detail": f"Granted {plan.name} to this workspace.",
                         "plan": plan.name, "status": sub.status})


class AdminEmailPreviewView(views.APIView):
    """Return the fully-wrapped HTML for a composed email so the admin can see
    exactly what recipients will get, before sending anything."""
    permission_classes = [IsAdminUser]

    def post(self, request):
        from apps.staff.mailer import render_email
        subject = (request.data.get("subject") or "").strip()
        body = request.data.get("body_html") or ""
        html, text = render_email(subject, body)
        return Response({"html": html, "text": text})


class AdminEmailSendView(views.APIView):
    """Send a composed email to a chosen audience. Modes:
      test   -> just the requesting admin (always safe to try)
      users  -> every registered user
      leads  -> Bot Check leads who haven't converted
      custom -> an explicit comma/space/newline-separated list
    """
    permission_classes = [IsAdminUser]

    def post(self, request):
        from apps.staff.mailer import send_broadcast
        subject = (request.data.get("subject") or "").strip()
        body = request.data.get("body_html") or ""
        mode = request.data.get("mode") or "test"
        if not subject or not body.strip():
            return Response({"detail": "Subject and body are required."}, status=400)

        if mode == "test":
            recipients = [request.user.email]
        elif mode == "users":
            recipients = list(User.objects.exclude(email="")
                              .values_list("email", flat=True))
        elif mode == "leads":
            from apps.intelligence.models import BotCheckLead
            # Exclude anyone who opted out. Re-mailing an unsubscribed address is
            # the actual offence under CAN-SPAM / CASL — not the first send — and
            # a promotional blast is exactly where it would happen, so it is
            # filtered here rather than trusted to the composer.
            recipients = list(BotCheckLead.objects
                              .filter(converted=False, unsubscribed_at__isnull=True)
                              .values_list("email", flat=True).distinct())
        elif mode == "custom":
            import re as _re
            raw = request.data.get("emails") or ""
            recipients = [e for e in _re.split(r"[\s,;]+", raw) if e]
        else:
            return Response({"detail": "Unknown audience."}, status=400)

        # De-duplicate while preserving order; guard against an empty audience.
        seen, unique = set(), []
        for e in recipients:
            el = e.strip().lower()
            if el and el not in seen:
                seen.add(el)
                unique.append(el)
        if not unique:
            return Response({"detail": "No recipients for that audience."}, status=400)

        sent = send_broadcast(subject, body, unique)
        return Response({"ok": True, "sent": sent, "recipients": len(unique)})


def _channel(user) -> str:
    """Acquisition label without the campaign suffix, so rows group by channel."""
    label = user.acquisition_source
    parts = [p.strip() for p in label.split(" / ")]
    return " / ".join(parts[:2]) if parts[0] != "referral" else " / ".join(parts[:2])


class AdminFunnelView(views.APIView):
    """Signup funnel by acquisition channel, for accounts created in the window.

    signups -> website added -> traffic received -> paying. "Paying" means an
    ACTIVE subscription; trialing and canceled accounts are not counted, so the
    last column cannot be inflated by free trials.
    """
    permission_classes = [IsAdminUser]

    def get(self, request):
        try:
            days = max(1, min(int(request.query_params.get("days", 30)), 365))
        except ValueError:
            days = 30
        since = timezone.now() - timedelta(days=days)
        users = list(User.objects.filter(date_joined__gte=since))
        ids = [u.id for u in users]

        # One query per stage, keyed by user, instead of a query per user.
        member = OrganizationMember.objects.filter(user_id__in=ids).values_list("user_id", "organization_id")
        orgs_of = {}
        for uid, oid in member:
            orgs_of.setdefault(uid, set()).add(oid)
        all_orgs = {o for v in orgs_of.values() for o in v}
        with_site = set(Website.objects.filter(organization_id__in=all_orgs).values_list("organization_id", flat=True))
        with_traffic = set(Website.objects.filter(organization_id__in=all_orgs, last_event_at__isnull=False)
                           .values_list("organization_id", flat=True))
        paying = set(Subscription.objects.filter(organization_id__in=all_orgs, status="active")
                     .values_list("organization_id", flat=True))

        rows = {}
        for u in users:
            r = rows.setdefault(_channel(u), {"channel": _channel(u), "signups": 0,
                                              "website_added": 0, "traffic_received": 0, "paying": 0})
            o = orgs_of.get(u.id, set())
            r["signups"] += 1
            r["website_added"] += bool(o & with_site)
            r["traffic_received"] += bool(o & with_traffic)
            r["paying"] += bool(o & paying)
        out = sorted(rows.values(), key=lambda r: -r["signups"])
        total = {k: sum(r[k] for r in out) for k in ("signups", "website_added", "traffic_received", "paying")}
        return Response({"days": days, "total": total, "channels": out})


def _tool_landing(path: str) -> str:
    """Which free tool a first-touch landing path belongs to, or ''."""
    from apps.intelligence.tooltrack import TOOLS
    p = (path or "").split("?")[0].rstrip("/")
    for slug in TOOLS:
        if p in (f"/tools/{slug}", f"/{slug}"):
            return slug
    return ""


class AdminToolsView(views.APIView):
    """Free-tool performance: opens, completions, and the signups and paying
    customers whose FIRST visit to the site was that tool.

    Opens/completions are cookie-less daily counters (page loads, not unique
    people). Signups are accounts whose first-touch landing page was the tool,
    so someone who tried a tool mid-journey is not credited to it. "Paying" is a
    live ACTIVE subscription, so free trials cannot inflate it.
    """
    permission_classes = [IsAdminUser]

    def get(self, request):
        from apps.intelligence.models import ToolDailyStat
        from apps.intelligence.tooltrack import TOOLS
        try:
            days = max(1, min(int(request.query_params.get("days", 30)), 365))
        except ValueError:
            days = 30
        since = timezone.now() - timedelta(days=days)
        stats = {t: {"tool": t, "views": 0, "completions": 0, "signups": 0, "paying": 0} for t in TOOLS}
        for s in ToolDailyStat.objects.filter(day__gte=since.date()):
            if s.tool in stats:
                stats[s.tool]["views"] += s.views
                stats[s.tool]["completions"] += s.completions

        users = [(u.id, _tool_landing((u.attribution or {}).get("landing_path")))
                 for u in User.objects.filter(date_joined__gte=since).only("id", "attribution")]
        users = [(uid, t) for uid, t in users if t]
        ids = [uid for uid, _ in users]
        orgs_of = {}
        for uid, oid in OrganizationMember.objects.filter(user_id__in=ids).values_list("user_id", "organization_id"):
            orgs_of.setdefault(uid, set()).add(oid)
        paying = set(Subscription.objects.filter(
            organization_id__in={o for v in orgs_of.values() for o in v}, status="active"
        ).values_list("organization_id", flat=True))
        for uid, tool in users:
            stats[tool]["signups"] += 1
            stats[tool]["paying"] += bool(orgs_of.get(uid, set()) & paying)
        rows = sorted(stats.values(), key=lambda r: -r["views"])
        return Response({"days": days, "tools": rows})
