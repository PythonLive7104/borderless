import csv
from datetime import timedelta

from django.db.models import Count, Q, Max, Sum
from django.db.models.functions import TruncDate
from django.http import HttpResponse
from django.utils import timezone
from rest_framework import generics, views
from rest_framework.response import Response

from apps.organizations.models import OrganizationMember
from apps.traffic.models import Visitor, TrafficEvent, Conversion, FalsePositiveReport
from .serializers import EventSerializer, VisitorSerializer

RANGES = {"today": 1, "7d": 7, "30d": 30, "90d": 90}


def _org_ids(user):
    return OrganizationMember.objects.filter(user=user).values_list("organization_id", flat=True)


def _events(user, params):
    qs = TrafficEvent.objects.select_related("website").filter(
        website__organization_id__in=_org_ids(user))
    if org := params.get("organization"):
        qs = qs.filter(website__organization_id=org)
    if website := params.get("website"):
        qs = qs.filter(website_id=website)
    return qs


def _days(params):
    return RANGES.get(params.get("range", "7d"), 7)


def _conversions(user, params):
    qs = Conversion.objects.filter(website__organization_id__in=_org_ids(user))
    if org := params.get("organization"):
        qs = qs.filter(website__organization_id=org)
    if website := params.get("website"):
        qs = qs.filter(website_id=website)
    return qs


class OverviewView(views.APIView):
    def get(self, request):
        days = _days(request.query_params)
        since = timezone.now() - timedelta(days=days)
        qs = _events(request.user, request.query_params).filter(created_at__gte=since)

        # Verified search crawlers are held out of traffic quality.
        #
        # Googlebot is automated, so it scores around 50 and classifies as
        # Suspicious — correctly. But the engine deliberately exempts verified
        # crawlers from rules (blocking them would be cloaking, which can get a
        # site dropped from search), so the customer cannot act on them and
        # should not be marked down for them. Counting them dragged "traffic
        # quality" below 100% and inflated "Suspicious + Fraud" on exactly the
        # sites that are indexed most often. They are reported separately rather
        # than hidden, so the numbers still reconcile.
        #
        # ad_reviewer is only ever set alongside verified_crawler, so this one
        # filter covers both.
        crawler_q = Q(signals__contains=["verified_crawler"])
        scored_q = ~crawler_q

        # ONE pass over the window, grouped by day, carrying every count the
        # headline needs. This used to be about nine separate scans of the same
        # rows (count, crawler count, per-class, conversions, per-day ...), three
        # of them filtering on the JSON `signals` column, which no index can
        # serve — roughly 2.5s at 300k events, re-run every poll. The totals are
        # sums of the daily rows, so the chart and the headline cannot disagree.
        per_day = list(
            qs.annotate(d=TruncDate("created_at")).values("d")
            .annotate(events=Count("id"),
                      visitors=Count("visitor", distinct=True),
                      human=Count("id", filter=Q(classification="human")),
                      crawlers=Count("id", filter=crawler_q),
                      conversions=Count("id", filter=Q(type="conversion")),
                      c_human=Count("id", filter=Q(classification="human") & scored_q),
                      c_suspicious=Count("id", filter=Q(classification="suspicious") & scored_q),
                      c_bot=Count("id", filter=Q(classification="bot") & scored_q),
                      c_fraud=Count("id", filter=Q(classification="fraud") & scored_q))
            .order_by("d"))

        total = sum(r["events"] for r in per_day)
        crawlers = sum(r["crawlers"] for r in per_day)
        scored_total = total - crawlers
        conversions = sum(r["conversions"] for r in per_day)
        by_class = {k: sum(r["c_" + k] for r in per_day)
                    for k in ("human", "suspicious", "bot", "fraud")}
        by_class = {k: v for k, v in by_class.items() if v}
        human = by_class.get("human", 0)

        # Distinct counts can't be summed across days (a visitor seen on two days
        # is one visitor), so they need their own aggregate.
        distinct = qs.aggregate(visitors=Count("visitor", distinct=True),
                                sessions=Count("session", distinct=True))
        visitors, sessions = distinct["visitors"], distinct["sessions"]
        revenue = float(_conversions(request.user, request.query_params)
                        .filter(created_at__gte=since).aggregate(s=Sum("revenue"))["s"] or 0)

        visitors_ts = [{"date": r["d"], "count": r["visitors"]} for r in per_day]
        # Same hold-out per day, or the chart would disagree with the headline.
        quality_ts = [{"date": r["d"],
                       "pct": round(r["human"] / (r["events"] - r["crawlers"]), 4)
                              if (r["events"] - r["crawlers"]) else 0}
                      for r in per_day]

        def top(field, limit=8):
            return [{"key": r[field] or "unknown", "count": r["n"]}
                    for r in qs.exclude(**{field: ""}).values(field).annotate(n=Count("id")).order_by("-n")[:limit]]

        # sources by utm_source ("" -> direct)
        src = {}
        for utm, n in (qs.values_list("session__utm_source").annotate(n=Count("id"))):
            key = utm or "direct"
            src[key] = src.get(key, 0) + n
        sources = sorted([{"key": k, "count": v} for k, v in src.items()], key=lambda x: -x["count"])[:8]

        return Response({
            "range": {"days": days},
            "totals": {
                "events": total, "visitors": visitors, "sessions": sessions,
                # Quality is over traffic the customer can actually act on,
                # i.e. everything except verified crawlers.
                "quality": round(human / scored_total, 4) if scored_total else 0.0,
                "human": human,
                "suspicious": by_class.get("suspicious", 0),
                "bot": by_class.get("bot", 0),
                "fraud": by_class.get("fraud", 0),
                "flagged": scored_total - human,
                "crawlers": crawlers,
                "scored_events": scored_total,
                "conversions": conversions,
                "conversion_rate": round(conversions / sessions, 4) if sessions else 0.0,
                "revenue": round(revenue, 2),
                "revenue_per_visitor": round(revenue / visitors, 2) if visitors else 0.0,
            },
            "timeseries": {"visitors": visitors_ts, "quality": quality_ts},
            "breakdowns": {
                "countries": top("country"),
                "devices": top("device"),
                "classifications": [{"key": k, "count": v} for k, v in by_class.items()],
                "sources": sources,
            },
        })


class VisitorListView(generics.ListAPIView):
    serializer_class = VisitorSerializer

    def get_queryset(self):
        p = self.request.query_params
        qs = Visitor.objects.select_related("website").filter(
            website__organization_id__in=_org_ids(self.request.user))
        if org := p.get("organization"):
            qs = qs.filter(website__organization_id=org)
        if website := p.get("website"):
            qs = qs.filter(website_id=website)
        if device := p.get("device"):
            qs = qs.filter(device=device)
        if country := p.get("country"):
            qs = qs.filter(country=country)
        if s := p.get("search"):
            qs = qs.filter(Q(visitor_id__icontains=s) | Q(ip__icontains=s))
        return qs.annotate(event_count=Count("events"), max_risk=Max("events__risk_score")).order_by("-last_seen")

    def get_serializer_context(self):
        """Load the workspace's IP allow/deny entries once for the whole page,
        rather than testing each visitor's IP against the database row by row."""
        ctx = super().get_serializer_context()
        from apps.rules.models import IPListEntry
        entries = IPListEntry.objects.filter(active=True)
        org = self.request.query_params.get("organization")
        entries = entries.filter(organization_id=org) if org else entries.filter(
            organization_id__in=_org_ids(self.request.user))
        ctx["ip_entries"] = list(entries)
        return ctx


class VisitorDetailView(views.APIView):
    def get(self, request, pk):
        v = (Visitor.objects.filter(website__organization_id__in=_org_ids(request.user))
             .filter(pk=pk).annotate(event_count=Count("events"), max_risk=Max("events__risk_score")).first())
        if not v:
            return Response(status=404)
        recent = v.events.order_by("-created_at")[:50]
        return Response({
            "visitor": VisitorSerializer(v).data,
            "sessions": v.sessions.count(),
            "events": EventSerializer(recent, many=True).data,
        })


class EventListView(generics.ListAPIView):
    """Click log — filterable traffic events."""
    serializer_class = EventSerializer

    def get_queryset(self):
        p = self.request.query_params
        qs = _events(self.request.user, p)
        for f in ("country", "device", "classification", "action", "type"):
            if v := p.get(f):
                qs = qs.filter(**{f: v})
        if mr := p.get("min_risk"):
            qs = qs.filter(risk_score__gte=mr)
        if s := p.get("search"):
            qs = qs.filter(Q(ip__icontains=s) | Q(url__icontains=s) | Q(visitor__visitor_id__icontains=s))
        return qs.select_related("visitor", "session").order_by("-created_at")


class EventReportView(views.APIView):
    """POST /analytics/events/<id>/report/ — "this was a real person".

    Feedback only: nothing about scoring, rules or blocking changes. Idempotent
    per user and event, so a double click can't pile up duplicates.
    """

    def post(self, request, pk):
        event = _events(request.user, {}).filter(pk=pk).first()
        if event is None:
            return Response({"detail": "Not found."}, status=404)
        note = str(request.data.get("note", ""))[:500]
        report, created = FalsePositiveReport.objects.get_or_create(
            event=event, user=request.user,
            defaults=dict(website=event.website, ip=event.ip, risk_score=event.risk_score,
                          classification=event.classification, action=event.action,
                          signals=list(event.signals or []), note=note))
        return Response({"reported": True, "created": created}, status=201 if created else 200)


class AgencyOverviewView(views.APIView):
    """GET /analytics/agency/ — every workspace the user belongs to, side by side.

    For agencies and consultants running several clients: who needs attention
    first. Read-only and scoped strictly to the caller's own memberships, so it
    can never show a workspace the user is not in. Numbers come from the same
    build_report the weekly email uses, so they match the dashboard. Capped at
    50 workspaces to bound the work.
    """

    def get(self, request):
        from apps.billing.models import Subscription
        from apps.organizations.models import OrganizationMember
        from .weekly_report import build_report

        members = list(OrganizationMember.objects
                       .filter(user=request.user).select_related("organization")[:50])
        subs = {s.organization_id: s for s in Subscription.objects.filter(
            organization_id__in=[m.organization_id for m in members])}
        rows = []
        for m in members:
            org = m.organization
            r = build_report(org.id)
            t, p = r["this_week"], r["last_week"]
            sub = subs.get(org.id)
            state = sub.access_state() if sub else {"locked": True, "reason": "none", "days_left": 0}
            q, pq = t["quality"], p["quality"]
            rows.append({
                "id": org.id, "name": org.name, "role": m.role,
                "sites": r["sites"], "has_traffic": r["has_traffic"],
                "events": t["events"], "flagged": t["flagged"], "quality": q,
                "quality_change": round(q - pq, 4) if q is not None and pq is not None else None,
                "would_have_acted": t["would_have_acted"], "monitor_sites": r["monitor_sites"],
                "estimated_exposure": r["estimated_exposure"],
                "access": {"locked": state["locked"], "reason": state["reason"], "days_left": state["days_left"]},
                "headline": r["recommendations"][0] if r["recommendations"] else "",
                "attention": bool(
                    state["locked"]
                    or (q is not None and q < 0.8)
                    or (q is not None and pq is not None and q <= pq - 0.10)),
            })
        # Needs attention first, then worst quality, then quiet/no-traffic ones last.
        rows.sort(key=lambda x: (not x["attention"], x["quality"] if x["quality"] is not None else 2, x["name"].lower()))
        from apps.billing.agency import status_for
        return Response({"period": "last 7 full days (UTC)", "workspaces": rows,
                         "agency": status_for(request.user)})


class ClientReportView(views.APIView):
    """GET /analytics/client-report/?organization=&range=7d|30d — white-label PDF.

    Any member of the workspace may download it; only Owners and Admins can
    change the branding (that is the organization PATCH, already manager-only).
    """

    def get(self, request):
        from apps.organizations.models import Organization, OrganizationMember
        from .client_report import RANGES, build_pdf

        org_id = request.query_params.get("organization")
        m = OrganizationMember.objects.filter(organization_id=org_id, user=request.user).first() if org_id else None
        if not m:
            return Response({"detail": "Not found."}, status=404)
        rng = request.query_params.get("range", "7d")
        if rng not in RANGES:
            return Response({"detail": "range must be 7d or 30d."}, status=400)
        org = Organization.objects.get(pk=org_id)
        slug = "".join(c if c.isalnum() else "-" for c in (org.report_brand_name or org.name).lower()).strip("-")[:40] or "report"
        return HttpResponse(build_pdf(org, rng), content_type="application/pdf", headers={
            "Content-Disposition": f'attachment; filename="{slug}-traffic-report-{rng}.pdf"'})


class SourcesView(views.APIView):
    def get(self, request):
        days = _days(request.query_params)
        since = timezone.now() - timedelta(days=days)
        qs = _events(request.user, request.query_params).filter(created_at__gte=since)
        agg = {}
        for utm, cls in qs.values_list("session__utm_source", "classification"):
            key = utm or "direct"
            row = agg.setdefault(key, {"key": key, "events": 0, "human": 0})
            row["events"] += 1
            if cls == "human":
                row["human"] += 1
        rows = []
        for r in agg.values():
            r["quality"] = round(r["human"] / r["events"], 4) if r["events"] else 0
            rows.append(r)
        rows.sort(key=lambda x: -x["events"])
        return Response({"sources": rows})


class ConversionsView(views.APIView):
    def get(self, request):
        days = _days(request.query_params)
        since = timezone.now() - timedelta(days=days)
        qs = _conversions(request.user, request.query_params).filter(created_at__gte=since)

        total = qs.count()
        revenue = float(qs.aggregate(s=Sum("revenue"))["s"] or 0)
        visitors = _events(request.user, request.query_params).filter(created_at__gte=since).values("visitor").distinct().count()

        def group(field):
            rows = (qs.values(field).annotate(n=Count("id"), rev=Sum("revenue")).order_by("-rev"))
            return [{"key": r[field] or "direct", "count": r["n"], "revenue": float(r["rev"] or 0)} for r in rows][:8]

        recent = [{
            "id": c.id, "event_name": c.event_name, "revenue": float(c.revenue), "currency": c.currency,
            "utm_source": c.utm_source or "direct", "utm_campaign": c.utm_campaign or "",
            "visitor_ref": c.visitor.visitor_id, "created_at": c.created_at,
        } for c in qs.select_related("visitor")[:50]]

        return Response({
            "totals": {
                "conversions": total,
                "revenue": round(revenue, 2),
                "revenue_per_visitor": round(revenue / visitors, 2) if visitors else 0.0,
                "avg_order_value": round(revenue / total, 2) if total else 0.0,
            },
            "by_campaign": group("utm_campaign"),
            "by_source": group("utm_source"),
            "recent": recent,
        })


REPORT_DIMENSIONS = {
    "country": "country", "device": "device", "browser": "browser", "os": "os",
    "classification": "classification", "action": "action",
    "utm_source": "session__utm_source", "utm_medium": "session__utm_medium",
    "utm_campaign": "session__utm_campaign",
}


class ReportView(views.APIView):
    """Group traffic by a chosen dimension. Returns JSON, or CSV when ?format=csv."""

    def get(self, request):
        p = request.query_params
        days = _days(p)
        since = timezone.now() - timedelta(days=days)
        dim = p.get("dimension", "country")
        field = REPORT_DIMENSIONS.get(dim, "country")
        qs = _events(request.user, p).filter(created_at__gte=since)

        grouped = (qs.values(field).annotate(
            events=Count("id"),
            visitors=Count("visitor", distinct=True),
            human=Count("id", filter=Q(classification="human")),
            conversions=Count("id", filter=Q(type="conversion")),
        ).order_by("-events"))

        rows = []
        for r in grouped:
            key = r[field] or ("direct" if dim.startswith("utm") else "unknown")
            rows.append({
                "key": key, "events": r["events"], "visitors": r["visitors"],
                "human": r["human"], "conversions": r["conversions"],
                "quality": round(r["human"] / r["events"], 4) if r["events"] else 0,
            })

        if p.get("export") == "csv":
            resp = HttpResponse(content_type="text/csv")
            resp["Content-Disposition"] = f'attachment; filename="report-{dim}.csv"'
            w = csv.writer(resp)
            w.writerow([dim, "events", "visitors", "human", "conversions", "quality_%"])
            for r in rows:
                w.writerow([r["key"], r["events"], r["visitors"], r["human"], r["conversions"], round(r["quality"] * 100, 1)])
            return resp

        return Response({"dimension": dim, "rows": rows,
                         "dimensions": list(REPORT_DIMENSIONS.keys())})


# Human-readable labels for the risk signals the engine records, so the funnel's
# "why filtered" list reads in plain language instead of raw signal keys.
SIGNAL_LABELS = {
    "known_bot": "Known bot user-agent",
    "automation": "Automation tool (headless/webdriver)",
    "headless": "Headless browser",
    "webdriver": "WebDriver / automation flag",
    "headless_fp": "Headless fingerprint",
    "datacenter": "Datacenter IP",
    "proxy": "Proxy / VPN",
    "no_fingerprint": "No browser fingerprint",
    "abnormal_rate": "Abnormal request rate",
    "bad_ja3": "Known-bad TLS fingerprint (JA3)",
    "ip_blocklisted": "IP on your block list",
    "ip_allowlisted": "IP on your allow list",
    "verified_crawler": "Verified search crawler",
}


class FunnelView(views.APIView):
    """The filtering funnel: of everything the engine checked, how much reached
    the page, how much was turned away, and why. This is the view that makes the
    protection visible — "10,000 checked -> 6,800 filtered" — instead of leaving
    people to wonder whether it's doing anything."""

    def get(self, request):
        p = request.query_params
        return Response(compute_funnel(_events(request.user, p), _days(p)))


def compute_funnel(base_qs, days):
    """The filtering funnel for any event queryset — used by the workspace-wide
    funnel and per-campaign (stream) stats, so both read identically."""
    since = timezone.now() - timedelta(days=days)
    # Decisions only: pageviews and server-side checks carry an action.
    # Conversions and custom events aren't gate decisions, so exclude them.
    qs = base_qs.filter(created_at__gte=since).exclude(type="conversion")

    total = qs.count()
    by_action = dict(qs.values_list("action").annotate(n=Count("id"))
                     .values_list("action", "n"))
    allowed = by_action.get("allow", 0)
    blocked = by_action.get("block", 0)
    redirected = by_action.get("redirect", 0)
    flagged = by_action.get("review", 0) + by_action.get("tag", 0)
    turned_away = blocked + redirected

    by_class = dict(qs.exclude(classification="")
                    .values_list("classification").annotate(n=Count("id"))
                    .values_list("classification", "n"))

    # Why traffic was turned away: aggregate the signals on filtered events.
    # Bounded pull so a huge window can't turn this into a slow scan.
    reason_counts = {}
    filtered_qs = qs.filter(action__in=["block", "redirect"])
    for sigs in filtered_qs.values_list("signals", flat=True)[:20000]:
        for s in (sigs or []):
            reason_counts[s] = reason_counts.get(s, 0) + 1
    reasons = sorted(
        ({"key": k, "label": SIGNAL_LABELS.get(k, k.replace("_", " ").title()),
          "count": v} for k, v in reason_counts.items()),
        key=lambda r: -r["count"])[:10]

    return {
        "range": {"days": days},
        "total": total,
        "passed": allowed,
        "turned_away": turned_away,
        "flagged": flagged,
        "pass_rate": round(allowed / total, 4) if total else 0.0,
        "filter_rate": round(turned_away / total, 4) if total else 0.0,
        "stages": [
            {"key": "checked", "label": "Traffic checked", "count": total},
            {"key": "allowed", "label": "Reached your page", "count": allowed},
            {"key": "flagged", "label": "Passed but flagged", "count": flagged},
            {"key": "redirected", "label": "Redirected away", "count": redirected},
            {"key": "blocked", "label": "Blocked", "count": blocked},
        ],
        "by_classification": [{"key": k, "count": v} for k, v in
                              sorted(by_class.items(), key=lambda x: -x[1])],
        "reasons": reasons,
    }


class SavingsView(views.APIView):
    """Estimated ad spend protected for a workspace — the retention headline.

    Read-only and member-level: any member may see what the product is saving
    them. Scopes to a single website when ?website= is passed, matching the rest
    of the dashboard.
    """
    def get(self, request):
        from apps.analytics.savings import savings_for
        org_id = request.query_params.get("organization")
        if not org_id or int(org_id) not in set(_org_ids(request.user)):
            return Response({"detail": "Not a member."}, status=403)
        data = savings_for(org_id, days=_days(request.query_params),
                           website_id=request.query_params.get("website"))
        return Response(data)


class WeeklyReportView(views.APIView):
    """The weekly report for a workspace, as JSON (GET) or sent to the caller
    as a test email (POST). Members only; always the caller's own address, so
    this cannot be used to mail anyone else."""

    def _org(self, request):
        from rest_framework.exceptions import NotFound, ValidationError
        raw = request.query_params.get("organization") or request.data.get("organization")
        try:
            oid = int(raw)
        except (TypeError, ValueError):
            raise ValidationError({"organization": "Required."})
        if oid not in set(_org_ids(request.user)):
            raise NotFound()
        return oid

    def get(self, request):
        from . import weekly_report as wr
        return Response(wr.build_report(self._org(request)))

    def post(self, request):
        from . import weekly_report as wr
        from .weekly_send import send_to
        if not send_to(request.user, wr.build_report(self._org(request))):
            return Response({"detail": "We couldn't send the email. Try again shortly."}, status=502)
        return Response({"sent_to": request.user.email})
