from rest_framework import serializers
from apps.traffic.models import Visitor, TrafficEvent


class EventSerializer(serializers.ModelSerializer):
    utm_campaign = serializers.CharField(source="session.utm_campaign", read_only=True)
    visitor_ref = serializers.CharField(source="visitor.visitor_id", read_only=True)
    website_name = serializers.CharField(source="website.name", read_only=True, default="")

    class Meta:
        model = TrafficEvent
        fields = ["id", "type", "visitor_ref", "ip", "country", "device", "browser", "os",
                  "url", "referrer", "risk_score", "classification", "action", "would_action", "tag",
                  "fingerprint", "fp_signals", "ja3", "ja4", "utm_campaign", "website_name",
                  # The risk signals, so the Click Log can say WHY a decision
                  # went the way it did. Without them a verified Googlebot shows
                  # as "Suspicious / Allow" with no explanation, which reads as
                  # the engine ignoring the customer's own rule.
                  "signals", "created_at"]


class VisitorSerializer(serializers.ModelSerializer):
    events = serializers.IntegerField(source="event_count", read_only=True)
    max_risk = serializers.IntegerField(read_only=True)
    website_name = serializers.CharField(source="website.name", read_only=True, default="")
    # Whether this visitor's IP is on the workspace allow/deny list, and which
    # entry matched — so the list can offer to change it. Matched server-side
    # because entries may be CIDR ranges, which the browser can't sensibly test.
    ip_rule = serializers.SerializerMethodField()

    def get_ip_rule(self, obj):
        entries = self.context.get("ip_entries") or []
        if not obj.ip or not entries:
            return None
        import ipaddress
        try:
            addr = ipaddress.ip_address(obj.ip)
        except ValueError:
            return None
        for entry in entries:
            try:
                net = ipaddress.ip_network(entry.value, strict=False)
            except ValueError:
                continue
            if addr in net:
                return {"id": entry.id, "kind": entry.kind, "value": entry.value}
        return None

    class Meta:
        model = Visitor
        fields = ["id", "visitor_id", "ip", "country", "device", "browser", "os", "fingerprint",
                  "first_seen", "last_seen", "events", "max_risk", "website_name", "ip_rule"]
