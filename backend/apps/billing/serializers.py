from rest_framework import serializers
from .models import BtcPayment, Plan, Subscription


class PlanSerializer(serializers.ModelSerializer):
    # Intervals that can really be bought right now: the plan prices it AND a
    # payment product exists for it. Lets the UI say "available soon" instead
    # of sending someone to a checkout that cannot start.
    available_intervals = serializers.SerializerMethodField()

    def get_available_intervals(self, obj):
        from django.conf import settings
        return [i for i in ("weekly", "monthly", "yearly")
                if obj.offers(i) and (obj.product_for(i) or settings.DEBUG)]

    class Meta:
        model = Plan
        fields = ["id", "slug", "name", "price", "price_monthly", "price_yearly",
                  "monthly_events", "monthly_ad_clicks",
                  "retention_days", "team_members", "max_websites", "max_redirects",
                  "max_websites_monthly", "max_redirects_monthly",
                  "max_websites_yearly", "max_redirects_yearly", "available_intervals"]


class SubscriptionSerializer(serializers.ModelSerializer):
    plan = PlanSerializer(read_only=True)
    period_end = serializers.SerializerMethodField()
    access = serializers.SerializerMethodField()
    covered_by_agency = serializers.SerializerMethodField()

    class Meta:
        model = Subscription
        fields = ["id", "plan", "status", "interval", "period_start", "period_end",
                  "trial_end", "access", "created_at", "auto_renew", "covered_by_agency"]

    def get_covered_by_agency(self, obj):
        return obj.covered_by_id is not None

    def get_period_end(self, obj):
        return obj.current_period()[1]

    def get_access(self, obj):
        return obj.access_state()


class BtcPaymentSerializer(serializers.ModelSerializer):
    plan_slug = serializers.CharField(source="plan.slug", read_only=True)
    plan_name = serializers.CharField(source="plan.name", read_only=True)
    # One human line for what this payment buys, so a private-domain payment,
    # which has no plan, still reads clearly in the UI and the admin.
    label = serializers.SerializerMethodField()

    class Meta:
        model = BtcPayment
        fields = ["id", "kind", "plan_slug", "plan_name", "label", "interval",
                  "amount_usd", "address", "status", "tx_reference",
                  "promo_code", "created_at", "reviewed_at"]
        read_only_fields = fields

    def get_label(self, obj):
        if obj.kind == BtcPayment.Kind.PRIVATE_DOMAIN:
            if obj.pd_renew_domain_id:
                return f"Renew {obj.pd_renew_domain.host}"
            if obj.pd_requested_domain_id:
                return obj.pd_requested_domain.host
            return obj.pd_requested_host or "Private domain"
        return obj.plan.name if obj.plan_id else "Plan"
