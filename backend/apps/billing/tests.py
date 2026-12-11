from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from apps.billing.models import INTERVAL_DAYS, Plan, Subscription
from apps.organizations.models import create_workspace


class AccessGatingTest(TestCase):
    def setUp(self):
        self.c = APIClient()
        self.c.post("/api/auth/register/", {"email": "g@example.com", "password": "testpass123", "first_name": "G"}, format="json")
        access = self.c.post("/api/auth/token/", {"email": "g@example.com", "password": "testpass123"}, format="json").json()["access"]
        self.c.credentials(HTTP_AUTHORIZATION=f"Bearer {access}")
        orgs = self.c.get("/api/organizations/").json()
        self.org = orgs[0]["id"] if isinstance(orgs, list) else orgs["results"][0]["id"]

    def test_trial_then_expired_then_paid(self):
        sub = Subscription.objects.get(organization_id=self.org)
        self.assertFalse(sub.access_state()["locked"])  # trialing
        sub.trial_end = timezone.now() - timedelta(days=1)
        sub.save()
        self.assertTrue(sub.access_state()["locked"])   # expired
        self.assertEqual(sub.access_state()["reason"], "trial_expired")
        # upgrade (dev checkout activates instantly)
        with override_settings(DEBUG=True), \
             patch("apps.billing.bachs.is_enabled", return_value=False):
            r = self.c.post("/api/billing/checkout/", {"organization": self.org, "plan": "plus"}, format="json")
        self.assertEqual(r.status_code, 200)
        sub.refresh_from_db()
        self.assertFalse(sub.access_state()["locked"])  # active
        self.assertEqual(sub.status, "active")


class MigratedSubscriptionTest(TestCase):
    """Guards the data the 0007/0008 migrations backfill.

    period_end is read by _deadline() for anything not trialing, so a NULL there
    reads as "period_ended" and locks a paying workspace out. The plan caps are
    what stops a paid tier handing out unlimited short links.
    """

    def test_active_subscription_without_period_end_is_locked_out(self):
        # This is the failure mode 0007 exists to prevent — pinned so nobody
        # reintroduces a nullable period_end without a backfill.
        sub = Subscription(status=Subscription.Status.ACTIVE, period_end=None)
        state = sub.access_state()
        self.assertTrue(state["locked"])
        self.assertEqual(state["reason"], "period_ended")

    def test_seeded_plans_cap_redirects_and_websites(self):
        from apps.billing.models import Plan
        for slug, redirects, websites in (("basic", 2, 5), ("plus", 5, 10), ("pro", 10, 20)):
            plan = Plan.objects.get(slug=slug)
            self.assertEqual(plan.max_redirects, redirects, slug)
            self.assertEqual(plan.max_websites, websites, slug)

    def test_no_paid_tier_is_left_unlimited(self):
        # billing/models.py: "No tier is unlimited in the weekly model."
        from apps.billing.models import Plan
        self.assertFalse(Plan.objects.filter(max_redirects=0).exists())
        self.assertFalse(Plan.objects.filter(max_websites=0).exists())


class PlanRebrandTest(TestCase):
    """0009 renames the rows to the tiers billing/views.py already looks up."""

    def test_plans_are_the_weekly_tiers(self):
        from apps.billing.models import Plan
        self.assertEqual(
            list(Plan.objects.exclude(slug="agency").order_by("sort").values_list("slug", "name", "price")),
            [("basic", "Basic", 25), ("plus", "Plus", 40), ("pro", "Pro", 70)])

    def test_old_monthly_slugs_are_gone(self):
        from apps.billing.models import Plan
        self.assertFalse(Plan.objects.filter(slug__in=["starter", "growth", "business"]).exists())

    def test_new_org_gets_the_basic_plan_on_trial(self):
        # signals.ensure_subscription looked up slug="starter", which no longer
        # exists — a new signup would have been left with no subscription at all.
        user = get_user_model().objects.create_user(
            username="rebrand@example.com", email="rebrand@example.com", password="testpass123")
        org = create_workspace(user, "Rebrand Co")
        sub = Subscription.objects.get(organization=org)
        self.assertEqual(sub.plan.slug, "basic")
        self.assertEqual(sub.status, Subscription.Status.TRIALING)
        self.assertFalse(sub.access_state()["locked"])


class ExpiryGatingTest(TestCase):
    """A workspace past its window loses the product, server-side."""

    def setUp(self):
        self.c = APIClient()
        self.c.post("/api/auth/register/", {"email": "x@example.com", "password": "testpass123",
                                            "first_name": "X"}, format="json")
        access = self.c.post("/api/auth/token/", {"email": "x@example.com", "password": "testpass123"},
                             format="json").json()["access"]
        self.c.credentials(HTTP_AUTHORIZATION=f"Bearer {access}")
        orgs = self.c.get("/api/organizations/").json()
        self.org = orgs[0]["id"] if isinstance(orgs, list) else orgs["results"][0]["id"]
        self.sub = Subscription.objects.get(organization_id=self.org)

    def _expire(self):
        self.sub.status = Subscription.Status.ACTIVE
        self.sub.period_end = timezone.now() - timedelta(hours=1)
        self.sub.trial_end = timezone.now() - timedelta(days=8)
        self.sub.save()

    def test_expired_workspace_is_locked(self):
        self._expire()
        from apps.billing.entitlements import workspace_locked
        self.assertTrue(workspace_locked(self.org))
        self.assertEqual(self.sub.access_state()["reason"], "period_ended")

    def test_expired_workspace_cannot_create_a_website(self):
        self._expire()
        r = self.c.post("/api/websites/", {"organization": self.org, "name": "Site",
                                           "domain": "example.com"}, format="json")
        self.assertEqual(r.status_code, 403)

    def test_expired_workspace_cannot_create_a_rule(self):
        self._expire()
        r = self.c.post("/api/rules/", {"organization": self.org, "name": "Block bots",
                                        "action": "block", "priority": 1}, format="json")
        self.assertEqual(r.status_code, 403)

    def test_expired_workspace_cannot_create_a_short_link(self):
        self._expire()
        r = self.c.post("/api/links/", {"organization": self.org,
                                        "destination_url": "https://example.com"}, format="json")
        self.assertEqual(r.status_code, 403)

    def test_entitled_workspace_can_still_create(self):
        # Trialing by default — the gate must not block a workspace in-window.
        r = self.c.post("/api/websites/", {"organization": self.org, "name": "Site",
                                           "domain": "example.com"}, format="json")
        self.assertIn(r.status_code, (200, 201))

    def test_reads_stay_open_so_they_can_reach_billing(self):
        self._expire()
        self.assertEqual(self.c.get("/api/websites/").status_code, 200)
        self.assertEqual(self.c.get(f"/api/billing/subscription/?organization={self.org}").status_code, 200)

    def test_enforce_access_revokes_engine_keys_for_an_expired_org(self):
        self._expire()
        with patch("apps.billing.management.commands.enforce_access.revoke_org") as revoke:
            call_command("enforce_access", "--org", str(self.org), verbosity=0)
        revoke.assert_called_once_with(self.org)

    def test_enforce_access_restores_an_entitled_org(self):
        with patch("apps.billing.management.commands.enforce_access.restore_org") as restore:
            call_command("enforce_access", "--org", str(self.org), verbosity=0)
        restore.assert_called_once_with(self.org)

    def test_renewal_restores_engine_access_immediately(self):
        self._expire()
        with override_settings(DEBUG=True), \
             patch("apps.billing.views.restore_org") as restore, \
             patch("apps.billing.bachs.is_enabled", return_value=False):
            r = self.c.post("/api/billing/checkout/",
                            {"organization": self.org, "plan": "plus"}, format="json")
        self.assertEqual(r.status_code, 200)
        restore.assert_called_once_with(self.org)
        self.sub.refresh_from_db()
        self.assertFalse(self.sub.access_state()["locked"])


class GrantPlanCommandTest(TestCase):
    """grant_plan must produce a subscription that actually reads as unlocked —
    the trap when doing this by hand is leaving period_end in the past."""

    def setUp(self):
        user = get_user_model().objects.create_user(
            username="grant@example.com", email="grant@example.com", password="testpass123")
        self.org = create_workspace(user, "Grant Co")

    def test_grants_an_active_plan_with_a_future_window(self):
        call_command("grant_plan", "--org", str(self.org.id), "--plan", "pro", verbosity=0)
        sub = Subscription.objects.get(organization=self.org)
        self.assertEqual(sub.plan.slug, "pro")
        self.assertEqual(sub.status, Subscription.Status.ACTIVE)
        self.assertGreater(sub.period_end, timezone.now())
        self.assertFalse(sub.access_state()["locked"])

    def test_accepts_a_slug_and_clears_a_stale_pending_plan(self):
        sub = Subscription.objects.get(organization=self.org)
        sub.pending_plan_slug = "plus"
        sub.save(update_fields=["pending_plan_slug"])
        call_command("grant_plan", "--org", self.org.slug, "--plan", "pro", verbosity=0)
        sub.refresh_from_db()
        self.assertEqual(sub.pending_plan_slug, "")

    def test_days_override(self):
        call_command("grant_plan", "--org", str(self.org.id), "--plan", "basic",
                     "--days", "30", verbosity=0)
        sub = Subscription.objects.get(organization=self.org)
        self.assertGreater(sub.period_end, timezone.now() + timedelta(days=29))

    def test_unknown_plan_is_rejected(self):
        from django.core.management.base import CommandError
        with self.assertRaises(CommandError):
            call_command("grant_plan", "--org", str(self.org.id), "--plan", "enterprise", verbosity=0)

    def test_granting_unlocks_the_redirect_feature(self):
        from django.utils import timezone as tz
        from apps.billing.models import link_shortener_enabled, redirect_limit
        from apps.links.models import ShortDomain
        # Redirects need a usable domain as well as a paid plan.
        ShortDomain.objects.get_or_create(
            host="trynb.cc",
            defaults={"active": True, "is_default": True, "verified_at": tz.now()})
        self.assertFalse(link_shortener_enabled(self.org.id))   # trialing
        call_command("grant_plan", "--org", str(self.org.id), "--plan", "pro", verbosity=0)
        self.assertTrue(link_shortener_enabled(self.org.id))
        self.assertEqual(redirect_limit(self.org.id), 10)


@override_settings(BACHS_PRODUCTS_MONTHLY={"basic": "", "plus": "", "pro": ""})
class MonthlyIntervalTest(TestCase):
    """Weekly and monthly are two prepaid window lengths on the same tier."""

    def setUp(self):
        self.c = APIClient()
        self.c.post("/api/auth/register/", {"email": "iv@example.com", "password": "testpass123",
                                            "first_name": "I"}, format="json")
        access = self.c.post("/api/auth/token/", {"email": "iv@example.com", "password": "testpass123"},
                             format="json").json()["access"]
        self.c.credentials(HTTP_AUTHORIZATION=f"Bearer {access}")
        orgs = self.c.get("/api/organizations/").json()
        self.org = orgs[0]["id"] if isinstance(orgs, list) else orgs["results"][0]["id"]

    def _checkout(self, plan, interval=None):
        body = {"organization": self.org, "plan": plan}
        if interval:
            body["interval"] = interval
        with override_settings(DEBUG=True), \
             patch("apps.billing.bachs.is_enabled", return_value=False):
            return self.c.post("/api/billing/checkout/", body, format="json")

    def test_monthly_prices_are_seeded(self):
        from apps.billing.models import Plan
        self.assertEqual(
            {p.slug: p.price_monthly for p in Plan.objects.exclude(slug="agency")},
            {"basic": 69, "plus": 119, "pro": 199})
        self.assertEqual(Plan.objects.get(slug="agency").price_monthly, 299)

    def test_monthly_is_cheaper_than_four_weeks(self):
        # If this ever inverts, the toggle is advertising a discount that isn't one.
        from apps.billing.models import Plan
        # Agency has no weekly price (it is sold monthly/yearly only), so there is
        # no four-week figure to undercut; its own tests cover its pricing.
        for p in Plan.objects.exclude(slug="agency"):
            self.assertLess(p.price_monthly, p.price * 4, p.slug)

    def test_weekly_checkout_gives_a_7_day_window(self):
        self.assertEqual(self._checkout("plus").status_code, 200)
        sub = Subscription.objects.get(organization_id=self.org)
        self.assertEqual(sub.interval, "weekly")
        self.assertEqual(sub.period_days, 7)

    def test_monthly_checkout_gives_a_30_day_window(self):
        self.assertEqual(self._checkout("plus", "monthly").status_code, 200)
        sub = Subscription.objects.get(organization_id=self.org)
        self.assertEqual(sub.interval, "monthly")
        self.assertEqual(sub.period_days, 30)
        # 30 days plus whatever trial time was left, thanks to rollover.
        self.assertGreater(sub.period_end, timezone.now() + timedelta(days=29))

    def test_defaults_to_weekly_when_no_interval_is_sent(self):
        self._checkout("basic")
        self.assertEqual(Subscription.objects.get(organization_id=self.org).interval, "weekly")

    def test_bad_interval_is_rejected(self):
        # Deliberately a value we will never sell. This test used to pass
        # "yearly", which stopped being invalid the day yearly billing shipped —
        # so it failed for the right reason and is now pinned to something that
        # cannot quietly become a real interval later.
        r = self._checkout("basic", "fortnightly")
        self.assertEqual(r.status_code, 400)
        self.assertIn("weekly", r.json()["detail"])

    def test_switching_interval_keeps_the_tier_and_rolls_days_over(self):
        self._checkout("pro", "weekly")
        sub = Subscription.objects.get(organization_id=self.org)
        weekly_end = sub.period_end
        self._checkout("pro", "monthly")
        sub.refresh_from_db()
        self.assertEqual(sub.plan.slug, "pro")
        self.assertEqual(sub.interval, "monthly")
        self.assertGreater(sub.period_end, weekly_end)   # no time lost in the switch

    def test_price_and_product_resolve_per_interval(self):
        from apps.billing.models import Plan
        pro = Plan.objects.get(slug="pro")
        self.assertEqual(pro.price_for("weekly"), 70)
        self.assertEqual(pro.price_for("monthly"), 199)
        pro.bachs_product_id = "prod_weekly"
        pro.bachs_product_id_monthly = "prod_monthly"
        self.assertEqual(pro.product_for("weekly"), "prod_weekly")
        self.assertEqual(pro.product_for("monthly"), "prod_monthly")

    def test_monthly_is_refused_while_the_tier_has_no_monthly_price(self):
        from apps.billing.models import Plan
        Plan.objects.filter(slug="basic").update(price_monthly=0)
        r = self._checkout("basic", "monthly")
        self.assertEqual(r.status_code, 400)
        self.assertIn("monthly", r.json()["detail"])

    def test_grant_plan_can_grant_monthly(self):
        call_command("grant_plan", "--org", str(self.org), "--plan", "pro",
                     "--interval", "monthly", verbosity=0)
        sub = Subscription.objects.get(organization_id=self.org)
        self.assertEqual(sub.interval, "monthly")
        self.assertEqual(sub.period_days, 30)


class SettlePendingCheckoutTest(TestCase):
    """A paid checkout must activate even when no webhook ever arrives —
    for weekly and monthly alike."""

    def setUp(self):
        user = get_user_model().objects.create_user(
            username="settle@example.com", email="settle@example.com", password="testpass123")
        self.org = create_workspace(user, "Settle Co")
        self.sub = Subscription.objects.get(organization=self.org)

    def _pending(self, slug="basic", interval="weekly"):
        self.sub.bachs_session_id = "cs_test_123"
        self.sub.pending_plan_slug = slug
        self.sub.pending_interval = interval
        self.sub.save()

    def _settle(self, session_payload, err=None):
        from apps.billing.views import settle_pending_checkout
        with patch("apps.billing.bachs.get_checkout_session", return_value=(session_payload, err)):
            return settle_pending_checkout(self.sub)

    def test_weekly_activates_from_a_paid_session(self):
        self._pending("basic", "weekly")
        self.assertTrue(self._settle({"status": "paid"}))
        self.sub.refresh_from_db()
        self.assertEqual(self.sub.plan.slug, "basic")
        self.assertEqual(self.sub.interval, "weekly")
        self.assertEqual(self.sub.period_days, 7)
        self.assertFalse(self.sub.access_state()["locked"])

    def test_monthly_activates_with_a_30_day_window(self):
        self._pending("pro", "monthly")
        self.assertTrue(self._settle({"data": {"payment_status": "succeeded"}}))
        self.sub.refresh_from_db()
        self.assertEqual(self.sub.plan.slug, "pro")
        self.assertEqual(self.sub.interval, "monthly")
        self.assertEqual(self.sub.period_days, 30)

    def test_pending_state_is_cleared_so_it_cannot_double_activate(self):
        self._pending()
        self.assertTrue(self._settle({"status": "completed"}))
        self.sub.refresh_from_db()
        self.assertEqual(self.sub.bachs_session_id, "")
        self.assertEqual(self.sub.pending_plan_slug, "")
        self.assertFalse(self._settle({"status": "completed"}))   # nothing left to settle

    def test_an_unpaid_session_does_not_activate(self):
        self._pending()
        self.assertFalse(self._settle({"status": "pending"}))
        self.sub.refresh_from_db()
        self.assertEqual(self.sub.status, Subscription.Status.TRIALING)

    def test_a_failed_status_never_activates_even_alongside_a_success_word(self):
        # Being slow to grant access is recoverable; granting it for a failed
        # payment is not — so an explicit failure always wins.
        self._pending()
        self.assertFalse(self._settle({"status": "completed", "payment_status": "failed"}))
        self.sub.refresh_from_db()
        self.assertEqual(self.sub.status, Subscription.Status.TRIALING)

    def test_an_api_error_does_not_activate(self):
        self._pending()
        self.assertFalse(self._settle(None, err="Bachs API error 500"))
        self.sub.refresh_from_db()
        self.assertEqual(self.sub.status, Subscription.Status.TRIALING)

    def test_boolean_paid_field_is_understood(self):
        self._pending()
        self.assertTrue(self._settle({"paid": True}))

    def test_reconcile_command_activates_a_paid_backlog(self):
        self._pending("plus", "monthly")
        with patch("apps.billing.bachs.is_enabled", return_value=True), \
             patch("apps.billing.bachs.get_checkout_session", return_value=({"status": "paid"}, None)):
            call_command("reconcile_payments", "--org", str(self.org.id), verbosity=0)
        self.sub.refresh_from_db()
        self.assertEqual(self.sub.plan.slug, "plus")
        self.assertEqual(self.sub.interval, "monthly")


@override_settings(DEBUG=False)
class NoFreeActivationTest(TestCase):
    """A priced plan must never activate without a payment."""

    def setUp(self):
        self.c = APIClient()
        self.c.post("/api/auth/register/", {"email": "f@example.com", "password": "testpass123",
                                            "first_name": "F"}, format="json")
        access = self.c.post("/api/auth/token/", {"email": "f@example.com", "password": "testpass123"},
                             format="json").json()["access"]
        self.c.credentials(HTTP_AUTHORIZATION=f"Bearer {access}")
        orgs = self.c.get("/api/organizations/").json()
        self.org = orgs[0]["id"] if isinstance(orgs, list) else orgs["results"][0]["id"]

    def _checkout(self, interval):
        return self.c.post("/api/billing/checkout/",
                           {"organization": self.org, "plan": "basic", "interval": interval},
                           format="json")

    @override_settings(BACHS_PRODUCTS={"basic": ""}, BACHS_PRODUCTS_MONTHLY={"basic": ""})
    def test_missing_product_id_refuses_instead_of_granting_free_access(self):
        with patch("apps.billing.bachs.is_enabled", return_value=True):
            r = self._checkout("weekly")
        self.assertEqual(r.status_code, 503)
        self.assertEqual(Subscription.objects.get(organization_id=self.org).status,
                         Subscription.Status.TRIALING)

    @override_settings(BACHS_PRODUCTS={"basic": "prod_weekly"}, BACHS_PRODUCTS_MONTHLY={"basic": ""})
    def test_a_missing_monthly_product_does_not_give_monthly_away(self):
        # The exact hole that was open while the monthly products were being set up.
        with patch("apps.billing.bachs.is_enabled", return_value=True):
            r = self._checkout("monthly")
        self.assertEqual(r.status_code, 503)
        self.assertEqual(Subscription.objects.get(organization_id=self.org).status,
                         Subscription.Status.TRIALING)

    def test_bachs_unconfigured_refuses_in_production(self):
        with patch("apps.billing.bachs.is_enabled", return_value=False):
            r = self._checkout("weekly")
        self.assertEqual(r.status_code, 503)

    @override_settings(DEBUG=True)
    def test_local_development_still_activates_instantly(self):
        with patch("apps.billing.bachs.is_enabled", return_value=False):
            r = self._checkout("weekly")
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.json()["activated"])


class SessionIdCaptureTest(TestCase):
    """The checkout session id must be found wherever Bachs puts it.

    Storing "" here is what left a paying customer on the free plan: the webhook
    had no id to match and reconciliation skipped the row entirely.
    """

    def test_id_is_found_at_every_shape_bachs_might_use(self):
        from apps.billing.views import _find_session_id
        shapes = [
            {"id": "cs_1"},
            {"data": {"id": "cs_1"}},
            {"data": {"object": {"id": "cs_1"}}},
            {"session": {"id": "cs_1"}},
            {"checkout_session": {"id": "cs_1"}},
            {"data": {"session": {"id": "cs_1"}}},
            {"reference": "cs_1"},
            {"data": {"reference": "cs_1"}},
            {"checkout_id": "cs_1"},
            {"session_id": "cs_1"},
        ]
        for shape in shapes:
            self.assertEqual(_find_session_id(shape), "cs_1", shape)

    def test_missing_id_returns_empty_rather_than_raising(self):
        from apps.billing.views import _find_session_id
        self.assertEqual(_find_session_id({"checkout_url": "https://pay.example"}), "")


class MonthlyCapsTest(TestCase):
    """Monthly buys a bigger allowance, not just a longer window."""

    EXPECTED = {           # slug: (weekly r/d, monthly r/d)
        "basic": ((2, 5), (5, 10)),
        "plus": ((5, 10), (10, 20)),
        "pro": ((10, 20), (20, 40)),
    }

    def test_every_tier_has_the_right_caps_per_interval(self):
        from apps.billing.models import Plan
        for slug, ((wr, wd), (mr, md)) in self.EXPECTED.items():
            p = Plan.objects.get(slug=slug)
            self.assertEqual((p.redirects_for("weekly"), p.websites_for("weekly")), (wr, wd), slug)
            self.assertEqual((p.redirects_for("monthly"), p.websites_for("monthly")), (mr, md), slug)

    def test_monthly_is_never_smaller_than_weekly(self):
        from apps.billing.models import Plan
        for p in Plan.objects.all():
            self.assertGreaterEqual(p.redirects_for("monthly"), p.redirects_for("weekly"), p.slug)
            self.assertGreaterEqual(p.websites_for("monthly"), p.websites_for("weekly"), p.slug)

    def test_an_unset_monthly_cap_falls_back_to_the_weekly_one(self):
        from apps.billing.models import Plan
        p = Plan.objects.get(slug="basic")
        p.max_redirects_monthly = 0
        self.assertEqual(p.redirects_for("monthly"), p.max_redirects)

    def test_limits_follow_the_interval_the_workspace_is_billed_on(self):
        from apps.billing.models import redirect_limit, website_limit
        user = get_user_model().objects.create_user(
            username="caps@example.com", email="caps@example.com", password="testpass123")
        org = create_workspace(user, "Caps Co")

        call_command("grant_plan", "--org", str(org.id), "--plan", "plus",
                     "--interval", "weekly", verbosity=0)
        self.assertEqual(redirect_limit(org.id), 5)
        self.assertEqual(website_limit(org.id), 10)

        call_command("grant_plan", "--org", str(org.id), "--plan", "plus",
                     "--interval", "monthly", verbosity=0)
        self.assertEqual(redirect_limit(org.id), 10)
        self.assertEqual(website_limit(org.id), 20)


class CurrentPlanIsOnlyWhenPaidTest(TestCase):
    """A workspace references a plan from signup, so the plan row alone must
    never be taken to mean they bought it."""

    def setUp(self):
        user = get_user_model().objects.create_user(
            username="cur@example.com", email="cur@example.com", password="testpass123")
        self.org = create_workspace(user, "Cur Co")
        self.sub = Subscription.objects.get(organization=self.org)

    def test_a_trialing_workspace_already_points_at_a_plan(self):
        # This is the state the dashboard was misreading as "current plan".
        self.assertEqual(self.sub.status, Subscription.Status.TRIALING)
        self.assertEqual(self.sub.plan.slug, "basic")
        self.assertFalse(self.sub.access_state()["locked"])

    def test_an_expired_workspace_still_points_at_a_plan(self):
        self.sub.status = Subscription.Status.ACTIVE
        self.sub.period_end = timezone.now() - timedelta(days=1)
        self.sub.save()
        state = self.sub.access_state()
        self.assertTrue(state["locked"])          # nothing to "renew"
        self.assertEqual(self.sub.plan.slug, "basic")

    def test_only_an_active_in_window_subscription_is_genuinely_on_a_plan(self):
        call_command("grant_plan", "--org", str(self.org.id), "--plan", "plus", verbosity=0)
        self.sub.refresh_from_db()
        self.assertEqual(self.sub.status, Subscription.Status.ACTIVE)
        self.assertFalse(self.sub.access_state()["locked"])


class PaymentMethodsTest(TestCase):
    """This endpoint decides what the public pricing page claims we accept, so
    it must never advertise a method checkout can't complete."""

    def test_crypto_is_always_offered(self):
        body = self.client.get("/api/billing/payment-methods/").json()
        self.assertTrue(body["crypto"])
        self.assertIn("crypto", body["methods"])

    def test_card_is_off_unless_enabled_on_the_bachs_account(self):
        with self.settings(BACHS_CARD_ENABLED=False):
            body = self.client.get("/api/billing/payment-methods/").json()
        self.assertFalse(body["card"])
        self.assertNotIn("card", body["methods"])

    def test_card_leads_when_enabled(self):
        """Card first: it's what a UK/US/CA/AU buyer expects to see."""
        with self.settings(BACHS_CARD_ENABLED=True):
            body = self.client.get("/api/billing/payment-methods/").json()
        self.assertTrue(body["card"])
        self.assertEqual(body["methods"][0], "card")

    def test_public_no_auth_required(self):
        """The marketing page asks before anyone has logged in."""
        self.assertEqual(self.client.get("/api/billing/payment-methods/").status_code, 200)


class PaymentFeeDisclosureTest(TestCase):
    """The pricing page reads these to decide what it says about the total. If
    the fee is ever passed back to the buyer, the page has to say so — silently
    advertising $70 while checkout charges $73.90 is the failure this guards."""

    def test_absorbed_by_default(self):
        """We cover the fee merchant-side, so there is nothing to disclose."""
        body = self.client.get("/api/billing/payment-methods/").json()
        self.assertEqual(body["fee_pct"], 0)
        self.assertEqual(body["fee_fixed"], 0)

    def test_published_when_passed_to_the_buyer(self):
        with self.settings(PAYMENT_FEE_PCT=5, PAYMENT_FEE_FIXED=0.40):
            body = self.client.get("/api/billing/payment-methods/").json()
        self.assertEqual(body["fee_pct"], 5)
        self.assertEqual(body["fee_fixed"], 0.40)

    def test_fee_matches_what_bachs_actually_charged(self):
        """Percent PLUS fixed, checked against real checkouts. A flat rate
        would understate the cheapest plan, which is the one ads sell."""
        from apps.billing import payment_methods as pm
        observed = {25: 1.65, 40: 2.40, 70: 3.90, 100: 5.40, 150: 7.90}
        with self.settings(PAYMENT_FEE_PCT=5, PAYMENT_FEE_FIXED=0.40):
            for price, fee in observed.items():
                self.assertEqual(pm.fee_for(price), fee, f"${price}")

    def test_no_fee_computed_when_absorbed(self):
        from apps.billing import payment_methods as pm
        with self.settings(PAYMENT_FEE_PCT=0, PAYMENT_FEE_FIXED=0):
            self.assertEqual(pm.fee_for(70), 0)


class AdClickMeterTest(TestCase):
    """Plans are sold in ad clicks now, so the number the dashboard shows has
    to be the number the pricing page promised."""

    def setUp(self):
        from apps.organizations.models import create_workspace
        from apps.websites.models import Website
        user = get_user_model().objects.create_user(
            username="ad@example.com", email="ad@example.com", password="testpass123")
        self.org = create_workspace(user, "Ad Co")
        self.site = Website.objects.create(organization=self.org, name="A",
                                           domain="a.example", tracking_id="adtrack1")
        self.c = APIClient()
        self.c.force_authenticate(user=user)

    def _session(self, sid, paid=True):
        from apps.traffic.models import Session, Visitor
        v, _ = Visitor.objects.get_or_create(website=self.site, visitor_id=f"v-{sid}")
        return Session.objects.create(website=self.site, visitor=v, session_id=sid,
                                      is_paid_click=paid,
                                      ad_platform="google_ads" if paid else "")

    def test_seeded_allowances(self):
        from apps.billing.models import Plan
        self.assertEqual(
            {p.slug: p.monthly_ad_clicks for p in Plan.objects.exclude(slug="agency")},
            {"basic": 10_000, "plus": 50_000, "pro": 150_000})
        # Agency allowance is per covered workspace and matches Basic.
        self.assertEqual(Plan.objects.get(slug="agency").monthly_ad_clicks, 10_000)

    def test_weekly_gets_a_quarter_of_the_monthly_allowance(self):
        from apps.billing.models import Plan
        basic = Plan.objects.get(slug="basic")
        self.assertEqual(basic.ad_clicks_for("monthly"), 10_000)
        self.assertEqual(basic.ad_clicks_for("weekly"), 2_500)

    def test_unlimited_stays_unlimited_on_both_intervals(self):
        from apps.billing.models import Plan
        p = Plan.objects.get(slug="pro")
        p.monthly_ad_clicks = 0
        self.assertEqual(p.ad_clicks_for("weekly"), 0)
        self.assertEqual(p.ad_clicks_for("monthly"), 0)

    def test_usage_counts_paid_sessions_only(self):
        for i in range(3):
            self._session(f"paid-{i}", paid=True)
        for i in range(5):
            self._session(f"organic-{i}", paid=False)
        body = self.c.get(f"/api/billing/usage/?organization={self.org.id}").json()
        self.assertEqual(body["ad_clicks"]["used"], 3)

    def test_usage_reports_the_plan_allowance_and_headroom(self):
        self._session("paid-1")
        body = self.c.get(f"/api/billing/usage/?organization={self.org.id}").json()
        ad = body["ad_clicks"]
        self.assertEqual(ad["limit"], 2_500)   # trial/weekly interval
        self.assertEqual(ad["remaining"], 2_499)
        self.assertEqual(ad["level"], "ok")


class RevokeWithdrawsShortLinksTest(TestCase):
    """Revoking an expired workspace must actually stop its short links.

    Regression: revoke_org deleted "shortlink:{slug}", but links are published
    under "shortlink:{host}:{slug}" — a slug is only meaningful together with
    its host, because two workspaces on different domains can share one. The
    delete therefore hit a retired key and the engine kept serving the link, so
    an expired workspace's redirects went on working indefinitely. The
    Cloudflare edge mirror was never cleared either.
    """

    def setUp(self):
        from django.utils import timezone
        from apps.links.models import ShortDomain, ShortLink
        user = get_user_model().objects.create_user(
            username="owner@revoke.example", email="owner@revoke.example",
            password="testpass123")
        self.org = create_workspace(user, "Revoke Co")
        self.domain = ShortDomain.objects.create(
            host="nobot.link", is_shared=True, active=True,
            verified_at=timezone.now())
        self.link = ShortLink.objects.create(
            organization=self.org, domain=self.domain, slug="promo",
            destination_url="https://example.com/offer")

    def test_revoke_withdraws_the_link_by_host_and_slug(self):
        from apps.billing.entitlements import revoke_org
        with patch("apps.links.sync.unpublish_link") as unpublish, \
             patch("apps.billing.entitlements._r"):
            revoke_org(self.org.id)
        # The host-aware helper is the only thing that knows every key a link
        # lives under (hosted, legacy, and the Cloudflare edge mirror).
        unpublish.assert_called_once_with("promo", "nobot.link")

    def test_a_link_on_a_retired_domain_is_still_withdrawn(self):
        # The domain going unusable must not strand the link published.
        from apps.billing.entitlements import revoke_org
        self.domain.active = False
        self.domain.save(update_fields=["active"])
        with patch("apps.links.sync.unpublish_link") as unpublish, \
             patch("apps.billing.entitlements._r"):
            revoke_org(self.org.id)
        unpublish.assert_called_once_with("promo", "nobot.link")

    def test_the_bare_slug_key_is_not_what_gets_deleted(self):
        # Guards the exact shape of the bug: if someone reverts to deleting the
        # un-hosted key directly, this fails.
        from apps.billing.entitlements import revoke_org
        with patch("apps.links.sync.unpublish_link"), \
             patch("apps.billing.entitlements._r") as r:
            revoke_org(self.org.id)
            deleted = [c.args[0] for c in r.return_value.delete.call_args_list if c.args]
        self.assertNotIn("shortlink:promo", deleted,
                         "revoke_org is deleting the retired un-hosted key again")


class YearlyIntervalTest(TestCase):
    """The third interval: pricing, caps and the Bachs product mapping."""

    def setUp(self):
        self.basic = Plan.objects.get(slug="basic")
        self.pro = Plan.objects.get(slug="pro")

    def test_seeded_yearly_prices(self):
        self.assertEqual(self.basic.price_yearly, 690)
        self.assertEqual(Plan.objects.get(slug="plus").price_yearly, 1190)
        self.assertEqual(self.pro.price_yearly, 1990)

    def test_yearly_is_cheaper_than_twelve_months(self):
        """The whole proposition. If this ever inverts, the annual plan is a
        worse deal than paying monthly and nobody should be sold it."""
        for plan in Plan.objects.filter(price_yearly__gt=0):
            with self.subTest(plan=plan.slug):
                self.assertLess(plan.price_yearly, plan.price_monthly * 12)

    def test_price_for_resolves_each_interval(self):
        self.assertEqual(self.basic.price_for("weekly"), self.basic.price)
        self.assertEqual(self.basic.price_for("monthly"), self.basic.price_monthly)
        self.assertEqual(self.basic.price_for("yearly"), self.basic.price_yearly)

    def test_caps_grow_with_the_window(self):
        for plan in Plan.objects.all():
            with self.subTest(plan=plan.slug):
                self.assertGreaterEqual(plan.redirects_for("yearly"), plan.redirects_for("monthly"))
                self.assertGreaterEqual(plan.websites_for("yearly"), plan.websites_for("monthly"))

    def test_unset_yearly_cap_inherits_monthly_not_weekly(self):
        """The cascade's whole point: a tier that doesn't set a yearly cap must
        not silently drop its customers back to the weekly allowance."""
        p = Plan(max_redirects=2, max_redirects_monthly=5, max_redirects_yearly=0)
        self.assertEqual(p.redirects_for("yearly"), 5)
        p2 = Plan(max_websites=5, max_websites_monthly=0, max_websites_yearly=0)
        self.assertEqual(p2.websites_for("yearly"), 5)

    def test_ad_clicks_scale_by_period(self):
        p = Plan(monthly_ad_clicks=10_000)
        self.assertEqual(p.ad_clicks_for("weekly"), 2_500)
        self.assertEqual(p.ad_clicks_for("monthly"), 10_000)
        self.assertEqual(p.ad_clicks_for("yearly"), 120_000)

    def test_unlimited_stays_unlimited_on_yearly(self):
        self.assertEqual(Plan(monthly_ad_clicks=0).ad_clicks_for("yearly"), 0)

    def test_yearly_period_is_365_days(self):
        self.assertEqual(INTERVAL_DAYS["yearly"], 365)

    @override_settings(BACHS_PRODUCTS_YEARLY={"basic": "prod_year"},
                       BACHS_PRODUCTS_MONTHLY={"basic": "prod_month"},
                       BACHS_PRODUCTS={"basic": "prod_week"})
    def test_product_for_never_falls_back_between_intervals(self):
        """Billing an annual signup against the monthly product would charge the
        wrong amount, so a missing yearly product must resolve to empty (which
        blocks checkout) rather than to the monthly one."""
        self.assertEqual(self.basic.product_for("yearly"), "prod_year")
        with override_settings(BACHS_PRODUCTS_YEARLY={"basic": ""}):
            self.assertEqual(self.basic.product_for("yearly"), "")

    def test_offers_follows_the_yearly_price(self):
        self.assertTrue(self.basic.offers("yearly"))
        self.assertFalse(Plan(price=0, price_monthly=0, price_yearly=0).offers("yearly"))


@override_settings(BACHS_WEBHOOK_SECRET="whsec_testsecret")
class BachsSignatureTest(TestCase):
    """Pins the scheme from docs.bachs.io/guides/webhooks/overview.

    This existed as a guess for months and rejected every live delivery, so the
    point of these tests is that the next person to touch it finds out at once.
    """

    BODY = b'{"type":"collection.succeeded","data":{"id":"evt_1"}}'

    def _sig(self, timestamp, body=None, secret="whsec_testsecret"):
        import hashlib
        import hmac
        msg = f"{timestamp}.".encode() + (body if body is not None else self.BODY)
        return hmac.new(secret.encode(), msg, hashlib.sha256).hexdigest()

    def _now(self):
        import time
        return str(int(time.time()))

    def test_accepts_a_correctly_signed_delivery(self):
        from apps.billing import bachs
        ts = self._now()
        self.assertTrue(bachs.verify_signature(self.BODY, self._sig(ts), ts))

    def test_accepts_the_v2_header_with_its_own_timestamp(self):
        from apps.billing import bachs
        ts = self._now()
        header = f"t={ts},v1={self._sig(ts)}"
        self.assertTrue(bachs.verify_signature(self.BODY, header))

    def test_accepts_any_matching_v1_during_a_secret_rotation(self):
        from apps.billing import bachs
        ts = self._now()
        header = f"t={ts},v1=deadbeef,v1={self._sig(ts)}"
        self.assertTrue(bachs.verify_signature(self.BODY, header))

    def test_signing_the_body_alone_is_rejected(self):
        """The exact bug that rejected eight live payments: no timestamp in the
        signed message."""
        import hashlib
        import hmac

        from apps.billing import bachs
        ts = self._now()
        body_only = hmac.new(b"whsec_testsecret", self.BODY, hashlib.sha256).hexdigest()
        self.assertFalse(bachs.verify_signature(self.BODY, body_only, ts))

    def test_rejects_a_tampered_body(self):
        from apps.billing import bachs
        ts = self._now()
        sig = self._sig(ts)
        self.assertFalse(bachs.verify_signature(self.BODY + b" ", sig, ts))

    def test_rejects_a_stale_delivery(self):
        """Replay protection: a validly-signed delivery from last week is not
        acceptable just because the digest matches."""
        import time

        from apps.billing import bachs
        old = str(int(time.time()) - 86_400)
        self.assertFalse(bachs.verify_signature(self.BODY, self._sig(old), old))

    def test_rejects_a_missing_timestamp(self):
        from apps.billing import bachs
        self.assertFalse(bachs.verify_signature(self.BODY, self._sig(self._now()), ""))

    def test_rejects_the_wrong_secret(self):
        from apps.billing import bachs
        ts = self._now()
        self.assertFalse(
            bachs.verify_signature(self.BODY, self._sig(ts, secret="whsec_other"), ts))

    @override_settings(BACHS_WEBHOOK_SECRET="")
    def test_rejects_everything_when_no_secret_is_configured(self):
        from apps.billing import bachs
        ts = self._now()
        self.assertFalse(bachs.verify_signature(self.BODY, self._sig(ts), ts))

    def test_the_endpoint_accepts_a_signed_post(self):
        """End to end through the view, including the header names."""
        ts = self._now()
        r = self.client.post(
            "/api/billing/webhooks/bachs/", data=self.BODY,
            content_type="application/json",
            HTTP_X_BACHS_SIGNATURE_V2=f"t={ts},v1={self._sig(ts)}")
        self.assertEqual(r.status_code, 200)

    def test_the_endpoint_rejects_an_unsigned_post(self):
        r = self.client.post("/api/billing/webhooks/bachs/", data=self.BODY,
                             content_type="application/json")
        self.assertEqual(r.status_code, 400)
