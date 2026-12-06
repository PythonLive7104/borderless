from django.conf import settings
from rest_framework import serializers
from apps.organizations.models import OrganizationMember
from .models import Website


class WebsiteSerializer(serializers.ModelSerializer):
    snippet = serializers.SerializerMethodField()
    live_state = serializers.SerializerMethodField()
    would_block_7d = serializers.SerializerMethodField()

    class Meta:
        model = Website
        fields = ["id", "organization", "name", "domain", "url", "tracking_id",
                  "status", "live_state", "last_event_at", "created_at", "strict_mode",
                  "protection_mode", "would_block_7d",
                  "safe_browsing_flagged", "safe_browsing_threats", "safe_browsing_checked_at",
                  "snippet_seen_at", "snippet"]
        read_only_fields = ["tracking_id", "status", "last_event_at", "created_at",
                            "snippet_seen_at"]

    def get_live_state(self, obj) -> str:
        return obj.live_state()

    def get_would_block_7d(self, obj) -> int:
        """Visitors a monitor-only site would have blocked or redirected this week."""
        if obj.protection_mode != Website.Mode.MONITOR:
            return 0
        from datetime import timedelta
        from django.utils import timezone
        from apps.traffic.models import TrafficEvent
        return (TrafficEvent.objects
                .filter(website=obj, created_at__gte=timezone.now() - timedelta(days=7))
                .exclude(would_action="").count())

    def get_snippet(self, obj) -> str:
        # Strict mode drops `async`: an async script can't hide the page before
        # it paints, which is the whole point of strict.
        if obj.strict_mode:
            return (
                f'<script src="{settings.TRACKER_URL}" '
                f'data-site-id="{obj.tracking_id}" data-strict="1"></script>'
            )
        return (
            f'<script async src="{settings.TRACKER_URL}" '
            f'data-site-id="{obj.tracking_id}"></script>'
        )

    def validate_organization(self, org):
        user = self.context["request"].user
        from apps.organizations.models import ensure_membership
        if not ensure_membership(user, org):
            raise serializers.ValidationError("You are not a member of this workspace.")
        return org
