"""Consume the events:traffic Redis stream (written by the Go engine) into Postgres.

Run:  python manage.py consume_traffic
"""
import json
import time
from datetime import datetime, timezone

import redis
from django.conf import settings
from django.core.management.base import BaseCommand

from apps.websites.models import Website
from apps.traffic.models import Visitor, Session, TrafficEvent, Conversion
from apps.traffic.paid_click import campaign_ref, classify as classify_paid
from apps.integrations.dispatch import dispatch
from apps.intelligence.service import enrich

def _redirect_site(org_id):
    """The per-workspace holder for redirect traffic, created on first use."""
    if not org_id:
        return None
    try:
        org_id = int(org_id)
    except (TypeError, ValueError):
        return None
    site = Website.objects.filter(organization_id=org_id, is_system=True).first()
    if site:
        return site
    from apps.organizations.models import Organization
    if not Organization.objects.filter(pk=org_id).exists():
        return None
    return Website.objects.create(organization_id=org_id, name="Redirects",
                                  domain="redirects.internal", is_system=True)


STREAM = "events:traffic"
GROUP = "traffic"
CONSUMER = "worker-1"


def _classify(score):
    if score >= 85:
        return "fraud"
    if score >= 70:
        return "bot"
    if score >= 40:
        return "suspicious"
    return "human"


def _behaviour(f: dict) -> dict:
    """Pull the behavioural fields out of a stream event into a compact dict.

    The engine emits -1 / "" for "unknown" (e.g. a pageview, which carries no
    behaviour); we keep only what was actually measured, so a pageview stores
    {} rather than a row full of -1s that a trainer would have to special-case.
    """
    out = {}
    for key, field in (("mm", "bh_mouse"), ("md", "bh_dirchg"), ("sc", "bh_scroll"),
                       ("kd", "bh_keys"), ("ttfi", "bh_ttfi")):
        raw = f.get(field)
        if raw not in (None, "", "-1"):
            try:
                out[key] = int(raw)
            except (TypeError, ValueError):
                pass
    if f.get("bh_pointer"):
        out["tp"] = f["bh_pointer"]
    if f.get("bh_synthetic") == "1":
        out["syn"] = True
    if f.get("bh_human") == "1":
        out["human"] = True
    return out


class Command(BaseCommand):
    help = "Consume traffic events from Redis Streams into Visitor/Session/TrafficEvent."

    def handle(self, *args, **opts):
        r = redis.from_url(settings.REDIS_URL, decode_responses=True)
        try:
            r.xgroup_create(STREAM, GROUP, id="0", mkstream=True)
        except redis.ResponseError:
            pass
        self.stdout.write(self.style.SUCCESS(f"Consuming {STREAM}..."))
        while True:
            try:
                resp = r.xreadgroup(GROUP, CONSUMER, {STREAM: ">"}, count=100, block=5000)
            except redis.ConnectionError:
                time.sleep(1); continue
            if not resp:
                continue
            for _stream, entries in resp:
                for entry_id, f in entries:
                    try:
                        self._ingest(f)
                    except Exception as e:  # never let one bad event stall the stream
                        self.stderr.write(f"skip {entry_id}: {e}")
                    r.xack(STREAM, GROUP, entry_id)

    def _ingest(self, f: dict):
        # Short-link click: bump the link's counters (works even without a site).
        slug = f.get("slug")
        if slug:
            from apps.links.models import ShortLink
            from django.db.models import F
            # A verified ad reviewer is neither a human customer nor a bot to
            # block: count it on its own so the human/bot split stays honest.
            is_reviewer = f.get("reviewer") == "1"
            is_human = (not is_reviewer) and f.get("classification") == "human"
            is_bot = not is_reviewer and not is_human
            ShortLink.objects.filter(slug=slug).update(
                clicks=F("clicks") + 1,
                human_clicks=F("human_clicks") + (1 if is_human else 0),
                bot_clicks=F("bot_clicks") + (1 if is_bot else 0),
                reviewer_clicks=F("reviewer_clicks") + (1 if is_reviewer else 0),
            )

        site = Website.objects.filter(tracking_id=f.get("site_id")).first()
        if not site:
            # A redirect with no website attached still has an owner. Park its
            # traffic on that workspace's internal holder so the visitor and
            # click log work for redirect-only customers, instead of silently
            # dropping every event.
            site = _redirect_site(f.get("org"))
        if not site:
            return  # genuinely unattributable — drop

        ts = datetime.fromtimestamp(int(f.get("ts", "0")), tz=timezone.utc)

        visitor, _ = Visitor.objects.get_or_create(
            website=site, visitor_id=f.get("visitor_id", "")[:64],
            defaults={"ip": f.get("ip") or None, "country": f.get("country", ""),
                      "device": f.get("device", ""), "browser": f.get("browser", ""), "os": f.get("os", "")},
        )
        # refresh latest signals
        Visitor.objects.filter(pk=visitor.pk).update(
            ip=f.get("ip") or None, country=f.get("country", ""),
            device=f.get("device", ""), browser=f.get("browser", ""), os=f.get("os", ""),
            fingerprint=f.get("fingerprint", ""),
        )

        # Paid or not is decided once, from the landing details of the FIRST
        # event in the session — later pageviews lose the click id, so deciding
        # per event would undercount to zero.
        is_paid, ad_platform = classify_paid(
            f.get("url", ""), f.get("utm_medium", ""), f.get("utm_source", ""))
        # Read from the same first-event landing URL and for the same reason:
        # later pageviews have lost the ValueTrack parameters, so reading them
        # per event would blank the campaign on everything after the entry hit.
        ad_campaign_id, ad_click_id = campaign_ref(f.get("url", ""))
        session, _ = Session.objects.get_or_create(
            website=site, session_id=f.get("session_id", "")[:64],
            defaults={
                "visitor": visitor, "landing_url": f.get("url", ""), "referrer": f.get("referrer", ""),
                "utm_source": f.get("utm_source", ""), "utm_medium": f.get("utm_medium", ""),
                "utm_campaign": f.get("utm_campaign", ""),
                "is_paid_click": is_paid, "ad_platform": ad_platform,
                "ad_campaign_id": ad_campaign_id, "ad_click_id": ad_click_id,
            },
        )

        event = TrafficEvent.objects.create(
            website=site, visitor=visitor, session=session,
            type=f.get("type", "pageview"), url=f.get("url", ""), referrer=f.get("referrer", ""),
            event_name=f.get("event_name", ""),
            ip=f.get("ip") or None, country=f.get("country", ""), device=f.get("device", ""),
            browser=f.get("browser", ""), os=f.get("os", ""), user_agent=f.get("ua", ""),
            is_headless=f.get("is_headless", "0") == "1",
            risk_score=int(f["risk_score"]) if f.get("risk_score") not in (None, "") else None,
            classification=f.get("classification", ""),
            confidence=float(f["confidence"]) if f.get("confidence") not in (None, "") else None,
            signals=json.loads(f.get("signals", "[]") or "[]"),
            action=f.get("action", "allow") or "allow",
            tag=f.get("tag", ""),
            would_action=(f.get("would_action", "") or "")[:8],
            fingerprint=f.get("fingerprint", ""),
            fp_signals=[x for x in (f.get("fp_flags", "") or "").split(",") if x],
            ja3=f.get("ja3", "") or "",
            ja4=f.get("ja4", "") or "",
            behaviour=_behaviour(f),
            is_reviewer=f.get("reviewer") == "1",
            reviewer_platform=f.get("reviewer_platform", "") or "",
            created_at=ts,
        )
        # IP intelligence enrichment (populates shared sets + adjusts this event)
        intel = enrich(f.get("ip") or "")
        if intel:
            delta, added, fields = 0, [], []
            if intel.get("datacenter"):
                delta += 25; added.append("datacenter_ip")
            if intel.get("proxy") or intel.get("vpn"):
                delta += 15; added.append("proxy_detected")
            if delta:
                event.risk_score = min((event.risk_score or 0) + delta, 100)
                sigs = list(event.signals or [])
                for a in added:
                    if a not in sigs:
                        sigs.append(a)
                event.signals = sigs
                event.classification = _classify(event.risk_score)
                fields += ["risk_score", "signals", "classification"]
            # backfill country from IP intelligence when the edge didn't supply one
            if intel.get("country") and not event.country:
                event.country = intel["country"]
                fields.append("country")
            if fields:
                event.save(update_fields=fields)

        if f.get("type") == "conversion":
            try:
                revenue = float(f.get("revenue") or 0)
            except (TypeError, ValueError):
                revenue = 0
            Conversion.objects.create(
                website=site, visitor=visitor, session=session,
                event_name=f.get("event_name", "") or "conversion",
                revenue=revenue, currency=f.get("currency", "") or "USD",
                utm_source=f.get("utm_source", ""), utm_campaign=session.utm_campaign,
                created_at=ts,
            )
        # fire webhooks (best-effort)
        org_id = site.organization_id
        dispatch(org_id, "traffic.classified", {
            "site_id": site.tracking_id, "visitor_id": visitor.visitor_id,
            "risk_score": event.risk_score, "classification": event.classification,
            "action": event.action, "country": event.country,
        })
        if (event.risk_score or 0) >= 85:
            dispatch(org_id, "risk.critical", {"site_id": site.tracking_id, "risk_score": event.risk_score, "visitor_id": visitor.visitor_id})
        elif (event.risk_score or 0) >= 70:
            dispatch(org_id, "risk.high", {"site_id": site.tracking_id, "risk_score": event.risk_score, "visitor_id": visitor.visitor_id})
        site.mark_event()
