from rest_framework import serializers
from .models import Organization, OrganizationMember, Invitation, Role


class OrganizationSerializer(serializers.ModelSerializer):
    role = serializers.SerializerMethodField()
    member_count = serializers.SerializerMethodField()

    class Meta:
        model = Organization
        fields = ["id", "name", "slug", "role", "member_count", "link_scan_optout",
                  "avg_cpc", "report_brand_name", "report_accent", "report_note",
                  "report_hide_attribution", "created_at"]
        read_only_fields = ["slug", "link_scan_optout", "created_at"]

    def validate_avg_cpc(self, value):
        if value is not None and value < 0:
            raise serializers.ValidationError("Average CPC can't be negative.")
        return value

    def validate_report_accent(self, value):
        import re
        if value and not re.fullmatch(r"#[0-9a-fA-F]{6}", value):
            raise serializers.ValidationError("Use a hex colour like #2563eb.")
        return value

    def get_role(self, obj):
        m = getattr(obj, "_member", None)
        return m.role if m else None

    def get_member_count(self, obj):
        return obj.members.count()

    def validate(self, attrs):
        if "link_scan_optout" in self.initial_data:
            raise serializers.ValidationError({"link_scan_optout": (
                "Workspace-wide scan overrides are no longer available. Verify destination "
                "domains and use the fresh safety recheck for flagged redirects.")})
        return attrs


class MemberSerializer(serializers.ModelSerializer):
    email = serializers.EmailField(source="user.email", read_only=True)
    first_name = serializers.CharField(source="user.first_name", read_only=True)
    last_name = serializers.CharField(source="user.last_name", read_only=True)

    class Meta:
        model = OrganizationMember
        fields = ["id", "email", "first_name", "last_name", "role", "created_at"]


class InvitationSerializer(serializers.ModelSerializer):
    class Meta:
        model = Invitation
        fields = ["id", "email", "role", "created_at", "accepted_at", "pending"]
        read_only_fields = ["created_at", "accepted_at", "pending"]

    def validate_role(self, value):
        if value == Role.OWNER:
            raise serializers.ValidationError("You cannot invite someone as Owner.")
        return value
