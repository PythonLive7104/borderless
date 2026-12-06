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


class CompedFlagTest(TestCase):
    def setUp(self):
        cache.clear()

    def test_comps_are_not_counted_as_customers(self):
        customer()
        s = customer()
        s.comped = True
        s.save()
        self.assertEqual(public_stats.ever_paid_raw(), 1)
        self.assertEqual(public_stats.currently_active_raw(), 1)

    def test_grant_plan_records_a_comp_unless_it_was_really_paid(self):
        from django.core.management import call_command
        from io import StringIO
        s = customer(status="trialing")
        call_command("grant_plan", "--org", str(s.organization_id), "--plan", "pro", stdout=StringIO())
        s.refresh_from_db()
        self.assertEqual((s.status, s.comped), ("active", True))
        s2 = customer(status="trialing")
        call_command("grant_plan", "--org", str(s2.organization_id), "--plan", "pro", "--paid", stdout=StringIO())
        s2.refresh_from_db()
        self.assertEqual((s2.status, s2.comped), ("active", False))

    def test_staff_change_plan_route_records_a_comp(self):
        staff = get_user_model().objects.create_user(
            username="st2@s.example", email="st2@s.example", password="x12345678", is_staff=True)
        org = create_workspace(staff, "Staff WS 2")
        c = APIClient()
        c.force_authenticate(staff)
        c.post("/api/billing/subscription/change/", {"organization": org.id, "plan": "pro"}, format="json")
        self.assertTrue(Subscription.objects.get(organization=org).comped)

    def test_a_real_payment_clears_the_comp(self):
        from apps.billing.views import _activate
        s = customer()
        s.comped = True
        s.save()
        _activate(s, s.plan, "monthly")                       # no paid_ref: still a comp
        s.refresh_from_db()
        self.assertTrue(s.comped)
        _activate(s, s.plan, "monthly", paid_ref="pay_123")   # real money
        s.refresh_from_db()
        self.assertFalse(s.comped)

    def test_mark_comped_command(self):
        from django.core.management import call_command
        from django.core.management.base import CommandError
        from io import StringIO
        s = customer()
        email = s.organization.owner.email
        call_command("mark_comped", email, "--dry-run", stdout=StringIO())
        s.refresh_from_db()
        self.assertFalse(s.comped)
        call_command("mark_comped", email.upper(), stdout=StringIO())
        s.refresh_from_db()
        self.assertTrue(s.comped)
        call_command("mark_comped", str(s.organization_id), "--unmark", stdout=StringIO())
        s.refresh_from_db()
        self.assertFalse(s.comped)
        with self.assertRaises(CommandError):
            call_command("mark_comped", "nobody@nowhere.example", stdout=StringIO())
