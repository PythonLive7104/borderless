"""Publish active rules to Redis, keyed per website tracking_id, for the Go engine."""
import json
import redis
from django.conf import settings
from apps.websites.models import Website
from .models import TrafficRule, IPListEntry

_client = None


def _r():
    global _client
    if _client is None:
        _client = redis.from_url(settings.REDIS_URL, decode_responses=True)
    return _client


def _serialize(rules) -> str:
    out = []
    for r in rules:
        out.append({
            "action": r.action, "tag": r.tag, "redirect_url": r.redirect_url,
            # Absent on payloads written before this existed; the engine treats
            # a missing value as "all", which is what those rules meant.
            "match": r.match,
            "conditions": [{"field": c.field, "operator": c.operator, "value": c.value}
                           for c in r.conditions.all()],
        })
    return json.dumps(out)


def build_link_payload(link) -> str:
    """Rules attached to one redirect. Only its own — a workspace-wide website
    rule shouldn't silently apply to a short link the user never associated
    with that site."""
    rules = (TrafficRule.objects.filter(short_link=link, active=True)
             .prefetch_related("conditions").order_by("priority", "id"))
    return _serialize(rules)


def build_payload(org_id, website_id=None) -> str:
    """Rules that apply to one website: its own rules PLUS workspace-wide rules
    (website is null), ordered by priority."""
    from django.db.models import Q
    rules = (TrafficRule.objects.filter(organization_id=org_id, active=True, short_link__isnull=True)
             .filter(Q(website__isnull=True) | Q(website_id=website_id))
             .prefetch_related("conditions").order_by("priority", "id"))
    return _serialize(rules)


def build_ipfilter_payload(org_id) -> str:
    entries = IPListEntry.objects.filter(organization_id=org_id, active=True)
    allow, deny = [], []
    for e in entries:
        (allow if e.kind == "allow" else deny).append(e.value)
    return json.dumps({"allow": allow, "deny": deny})


def publish_mode(tracking_id, mode, client=None):
    """Tell the engine whether a site is monitor-only. The key exists only for
    monitor-only sites, so a missing key (Redis flushed, old data) means
    "protect" — the engine never silently stops enforcing."""
    try:
        c = client or _r()
        if mode == Website.Mode.MONITOR:
            c.set(f"mode:{tracking_id}", "monitor")
        else:
            c.delete(f"mode:{tracking_id}")
    except Exception:
        pass


def publish_org(org_id):
    """Write the org's active rules + IP filter to every website it owns."""
    try:
        ip_data = build_ipfilter_payload(org_id)
        c = _r()
        for wid, tid, mode in Website.objects.filter(organization_id=org_id).values_list(
                "id", "tracking_id", "protection_mode"):
            publish_mode(tid, mode, c)
            c.set(f"rules:{tid}", build_payload(org_id, wid))  # per-website: global + its own
            c.set(f"ipfilter:{tid}", ip_data)
            c.set(f"site:{tid}", str(org_id))  # binds API keys to this site on the shield
    except Exception:
        pass  # Redis outage must not break the control plane
