from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from apps.billing import public_stats
from apps.billing.models import Plan, Subscription
from apps.organizations.models import create_workspace

_n = 0


def customer(status="active", days=10, staff=False, plan_slug="basic"):
    global _n
    _n += 1
    u = get_user_model().objects.create_user(
        username=f"c{_n}@s.example", email=f"c{_n}@s.example", password="x12345678", is_staff=staff)
    org = create_workspace(u, f"Org {_n}")
    sub = Subscription.objects.get(organization=org)
    sub.plan = Plan.objects.get(slug=plan_slug)
    sub.status = status
    sub.period_end = timezone.now() + timedelta(days=days)
    sub.save()
    return sub


class PublicStatsTest(TestCase):
    def setUp(self):
        cache.clear()

    def test_rounds_down_and_withholds_small_numbers(self):
        self.assertIsNone(public_stats.round_down(0))
        self.assertIsNone(public_stats.round_down(9))
        self.assertEqual(public_stats.round_down(10), 10)
        self.assertEqual(public_stats.round_down(24), 20)

    def test_ever_paid_counts_lapsed_and_canceled_but_not_trials_or_staff(self):
        customer()                                   # active now
        customer(days=-5)                            # active, lapsed: still a customer who paid
        customer(status="canceled")                  # cancelled after paying
        customer(status="trialing")                  # a trial is not a customer
        customer(staff=True)                         # our own staff
        self.assertEqual(public_stats.ever_paid_raw(), 3)
        self.assertEqual(public_stats.currently_active_raw(), 1)

    @override_settings(PUBLIC_CUSTOMER_COUNT=False)
    def test_off_by_default_publishes_nothing_even_with_customers(self):
        for _ in range(25):
            customer()
        self.assertEqual(APIClient().get("/api/billing/public-stats/").json(), {"customers_paid": None})

    @override_settings(PUBLIC_CUSTOMER_COUNT=True)
    def test_when_enabled_it_exposes_only_the_rounded_number(self):
        for _ in range(24):
            customer()
        r = APIClient().get("/api/billing/public-stats/")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json(), {"customers_paid": 20})

    @override_settings(PUBLIC_CUSTOMER_COUNT=True)
    def test_enabled_but_below_ten_says_null(self):
        for _ in range(3):
            customer()
        self.assertEqual(APIClient().get("/api/billing/public-stats/").json(), {"customers_paid": None})


class ChangePlanIsStaffOnlyTest(TestCase):
    """Regression: this endpoint once gave any workspace owner a paid plan for free."""

    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="own@s.example", email="own@s.example", password="x12345678")
        self.org = create_workspace(self.user, "Free Rider")
        self.body = {"organization": self.org.id, "plan": "pro", "interval": "yearly"}

    def test_an_owner_cannot_activate_a_plan_without_paying(self):
        c = APIClient()
        c.force_authenticate(self.user)
        r = c.post("/api/billing/subscription/change/", self.body, format="json")
        self.assertEqual(r.status_code, 403)
        sub = Subscription.objects.get(organization=self.org)
        self.assertEqual(sub.status, "trialing")
        self.assertEqual(sub.plan.slug, "basic")

    def test_anonymous_is_refused(self):
        self.assertIn(APIClient().post("/api/billing/subscription/change/", self.body, format="json").status_code, (401, 403))

    def test_staff_can_still_comp_an_account(self):
        staff = get_user_model().objects.create_user(
            username="st@s.example", email="st@s.example", password="x12345678", is_staff=True)
        staff_org = create_workspace(staff, "Staff WS")
        c = APIClient()
        c.force_authenticate(staff)
        r = c.post("/api/billing/subscription/change/",
                   {"organization": staff_org.id, "plan": "pro", "interval": "monthly"}, format="json")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(Subscription.objects.get(organization=staff_org).status, "active")
