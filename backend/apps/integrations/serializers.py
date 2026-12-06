from rest_framework import serializers
from . import netsafe
from .models import APIKey, Webhook, WebhookDelivery, WEBHOOK_EVENTS


class APIKeySerializer(serializers.ModelSerializer):
    class Meta:
        model = APIKey
        fields = ["id", "organization", "name", "prefix", "last_used", "revoked", "created_at"]
        read_only_fields = ["prefix", "last_used", "revoked", "created_at"]


class WebhookSerializer(serializers.ModelSerializer):
    class Meta:
        model = Webhook
        fields = ["id", "organization", "url", "events", "active", "secret", "created_at"]
        read_only_fields = ["secret", "created_at"]

    def validate_url(self, url):
        # We POST to this from our own servers, so it must not be able to point
        # at anything only our network can reach (SSRF).
        err = netsafe.check_fetch_url(url)
        if err:
            raise serializers.ValidationError(err)
        return url

    def validate_events(self, events):
        bad = [e for e in events if e not in WEBHOOK_EVENTS]
        if bad:
            raise serializers.ValidationError(f"Unknown events: {', '.join(bad)}")
        if not events:
            raise serializers.ValidationError("Select at least one event.")
        return events


class DeliverySerializer(serializers.ModelSerializer):
    class Meta:
        model = WebhookDelivery
        fields = ["id", "event", "success", "status_code", "attempts", "created_at"]
