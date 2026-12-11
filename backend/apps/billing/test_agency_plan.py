from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from apps.billing import agency
from apps.billing.models import PaymentRecord, Plan, Subscription
from apps.billing.public_stats import ever_paid_raw
from apps.billing.views import _activate
from apps.organizations.models import OrganizationMember, Role, create_workspace


def user(email):
    return get_user_model().objects.create_user(username=email, email=email, password="x12345678")


def plans():
    Plan.objects.get_or_create(slug="basic", defaults=dict(
        name="Basic", price=25, price_monthly=69, price_yearly=690, monthly_events=100000, sort=1))
    return Plan.objects.get(slug="agency")      # seeded by the migration


class AgencyPlanTest(TestCase):
    def setUp(self):
        self.plan = plans()
        self.owner = user("boss@agency.example")
        self.hq = create_workspace(self.owner, "HQ")
        self.clients = [create_workspace(self.owner, f"Client {i}") for i in range(1, 12)]   # 11 -> over the cap
        self.sub = Subscription.objects.get(organization=self.hq)

    def buy(self, interval="monthly", ref="cs_ag_1"):
        with patch("apps.billing.views.restore_org"), patch("apps.billing.views._notify_activation"):
            _activate(self.sub, self.plan, interval, paid_ref=ref)
        self.sub.refresh_from_db()

    def test_plan_is_seeded_monthly_and_yearly_only(self):
        self.assertEqual((self.plan.price_monthly, self.plan.price_yearly), (299, 2990))
        self.assertTrue(self.plan.offers("monthly") and self.plan.offers("yearly"))
        self.assertFalse(self.plan.offers("weekly"))

    def test_covers_the_owner_up_to_ten_workspaces_including_the_parent(self):
        self.buy()
        covered = Subscription.objects.filter(covered_by=self.sub)
        self.assertEqual(covered.count(), 9)                     # + the parent = 10
        # oldest first: HQ then Client 1..9; clients 10 and 11 are left out
        left_out = Subscription.objects.filter(organization__in=self.clients[9:])
        self.assertTrue(all(s.covered_by_id is None and s.plan.slug != "agency" for s in left_out))
        for s in covered:
            self.assertEqual((s.plan.slug, s.status, s.period_end), ("agency", "active", self.sub.period_end))
        self.assertEqual(agency.status_for(self.owner)["covered"], 10)

    def test_mirrors_earn_no_referral_and_are_not_extra_customers(self):
        self.buy()
        self.assertEqual(PaymentRecord.objects.count(), 1)       # one payment, one record
        self.assertEqual(ever_paid_raw(), 1)                     # not 10

    def test_a_workspace_with_its_own_paid_plan_keeps_it_and_takes_no_slot(self):
        basic = Plan.objects.get(slug="basic")
        mine = Subscription.objects.get(organization=self.clients[0])
        mine.plan, mine.status, mine.period_end = basic, "active", timezone.now() + timedelta(days=20)
        mine.save()
        self.buy()
        mine.refresh_from_db()
        self.assertEqual((mine.plan.slug, mine.covered_by_id), ("basic", None))
        self.assertEqual(Subscription.objects.filter(covered_by=self.sub).count(), 9)

    def test_workspaces_you_merely_belong_to_are_never_covered(self):
        other = create_workspace(user("someone@else.example"), "Not yours")
        OrganizationMember.objects.create(organization=other, user=self.owner, role=Role.ADMIN)
        self.buy()
        self.assertIsNone(Subscription.objects.get(organization=other).covered_by_id)

    def test_new_workspace_is_covered_immediately_while_there_is_room(self):
        for org in self.clients[5:]:            # drop to 6 workspaces so there is room
            org.delete()
        self.buy()
        c = APIClient(); c.force_authenticate(self.owner)
        r = c.post("/api/organizations/", {"name": "Fresh client"}, format="json")
        self.assertEqual(r.status_code, 201, r.content)
        fresh = Subscription.objects.get(organization_id=r.json()["id"])
        self.assertEqual((fresh.plan.slug, fresh.covered_by_id), ("agency", self.sub.pk))

    def test_renewal_extends_every_covered_workspace(self):
        self.buy()
        first_end = self.sub.period_end
        self.buy(ref="cs_ag_2")
        child = Subscription.objects.filter(covered_by=self.sub).first()
        self.assertGreater(self.sub.period_end, first_end)
        self.assertEqual(child.period_end, self.sub.period_end)

    def test_black_friday_code_doubles_the_agency_period_for_every_workspace(self):
        from django.test import override_settings
        with override_settings(BLACKFRIDAY_CODE="BF", BLACKFRIDAY_ENDS=""):
            with patch("apps.billing.views.restore_org"), patch("apps.billing.views._notify_activation"):
                _activate(self.sub, self.plan, "monthly", paid_ref="cs_bf", promo="BF")
        self.sub.refresh_from_db()
        days = (self.sub.period_end - self.sub.period_start).days
        self.assertGreaterEqual(days, 58)                        # ~2 months, not 1
        child = Subscription.objects.filter(covered_by=self.sub).first()
        self.assertEqual(child.period_end, self.sub.period_end)

    def test_black_friday_code_is_rejected_on_agency_yearly(self):
        from django.test import override_settings
        c = APIClient(); c.force_authenticate(self.owner)
        with override_settings(BLACKFRIDAY_CODE="BF", BLACKFRIDAY_ENDS=""):
            r = c.post("/api/billing/checkout/", {"organization": self.hq.id, "plan": "agency",
                                                  "interval": "yearly", "promo_code": "BF"}, format="json")
        self.assertEqual(r.status_code, 400)
        self.assertIn("monthly", r.json()["detail"])

    def test_only_the_owner_may_buy_it(self):
        admin = user("admin@agency.example")
        OrganizationMember.objects.create(organization=self.hq, user=admin, role=Role.ADMIN)
        c = APIClient(); c.force_authenticate(admin)
        r = c.post("/api/billing/checkout/", {"organization": self.hq.id, "plan": "agency", "interval": "monthly"}, format="json")
        self.assertEqual(r.status_code, 403)

    def test_weekly_is_refused(self):
        c = APIClient(); c.force_authenticate(self.owner)
        r = c.post("/api/billing/checkout/", {"organization": self.hq.id, "plan": "agency", "interval": "weekly"}, format="json")
        self.assertEqual(r.status_code, 400)

    def test_buying_a_plan_of_its_own_detaches_a_covered_workspace(self):
        self.buy()
        child = Subscription.objects.filter(covered_by=self.sub).first()
        basic = Plan.objects.get(slug="basic")
        with patch("apps.billing.views.restore_org"), patch("apps.billing.views._notify_activation"):
            _activate(child, basic, "monthly", paid_ref="cs_own_1")
        child.refresh_from_db()
        self.assertIsNone(child.covered_by_id)


class AvailabilityTest(TestCase):
    def test_not_buyable_until_a_payment_product_exists(self):
        from django.test import override_settings
        plans()
        c = APIClient(); c.force_authenticate(user("x@agency.example"))

        def agency_row():
            rows = c.get("/api/billing/plans/").json()
            return next(r for r in rows if r["slug"] == "agency")

        with override_settings(DEBUG=False, BACHS_PRODUCTS_MONTHLY={}, BACHS_PRODUCTS_YEARLY={}):
            self.assertEqual(agency_row()["available_intervals"], [])
            Plan.objects.filter(slug="agency").update(bachs_product_id_monthly="prod_m")
            self.assertEqual(agency_row()["available_intervals"], ["monthly"])      # never weekly
            Plan.objects.filter(slug="agency").update(bachs_product_id_yearly="prod_y")
            self.assertEqual(agency_row()["available_intervals"], ["monthly", "yearly"])
