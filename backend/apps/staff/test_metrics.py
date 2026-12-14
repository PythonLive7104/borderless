from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from apps.billing.models import PaymentRecord, Plan, Subscription
from apps.organizations.models import create_workspace

from . import metrics


def user(email, **kw):
    return get_user_model().objects.create_user(username=email, email=email, password="x12345678", **kw)


class MetricsTest(TestCase):
    def setUp(self):
        self.basic = Plan.objects.get_or_create(slug="basic", defaults=dict(
            name="Basic", price=25, price_monthly=69, price_yearly=690, monthly_events=100000, sort=1))[0]
        self.agency = Plan.objects.get(slug="agency")      # seeded by migration
        self.now = timezone.now()

    def customer(self, email, plan, interval, *, status="active", days_left=10, comped=False, staff=False):
        u = user(email, is_staff=staff)
        org = create_workspace(u, "W")
        Subscription.objects.filter(organization=org).update(
            plan=plan, interval=interval, status=status, comped=comped,
            period_end=self.now + timedelta(days=days_left))
        return org

    def test_mrr_is_the_monthly_equivalent_per_interval_not_the_weekly_price(self):
        self.customer("m@x.example", self.basic, "monthly")        # $69 / 30d  -> 69
        self.customer("y@x.example", self.basic, "yearly")         # $690 / 365d*30 -> 56.71
        self.customer("w@x.example", self.basic, "weekly")         # $25 / 7d*30 -> 107.14
        m = metrics.build(30)
        self.assertEqual(m["paying"]["customers"], 3)
        self.assertAlmostEqual(m["paying"]["mrr"], 69 + 690 / 365 * 30 + 25 / 7 * 30, places=1)

    def test_agency_counts_at_its_real_price_and_covered_workspaces_are_not_extra_customers(self):
        parent = self.customer("a@x.example", self.agency, "monthly")
        child = self.customer("b@x.example", self.agency, "monthly")
        Subscription.objects.filter(organization=child).update(
            covered_by=Subscription.objects.get(organization=parent))
        m = metrics.build(30)
        self.assertEqual(m["paying"]["customers"], 1)
        self.assertAlmostEqual(m["paying"]["mrr"], 299, places=1)
        self.assertEqual(m["agency"]["accounts"], 1)
        self.assertEqual(m["agency"]["covered_workspaces"], 1)

    def test_trials_comps_staff_lapsed_and_canceled_are_not_paying(self):
        self.customer("t@x.example", self.basic, "monthly", status="trialing")
        self.customer("c@x.example", self.basic, "monthly", comped=True)
        self.customer("s@x.example", self.basic, "monthly", staff=True)
        self.customer("l@x.example", self.basic, "monthly", days_left=-3)           # period over
        self.customer("x@x.example", self.basic, "monthly", status="canceled")
        m = metrics.build(30)
        self.assertEqual((m["paying"]["customers"], m["paying"]["mrr"]), (0, 0))

    def test_cash_comes_only_from_real_payment_records_in_the_window(self):
        org = self.customer("p@x.example", self.basic, "monthly")
        PaymentRecord.objects.create(organization=org, reference="r1", plan_name="Basic",
                                     interval="monthly", amount_usd=69, paid_at=self.now - timedelta(days=5))
        PaymentRecord.objects.create(organization=org, reference="r2", plan_name="Basic",
                                     interval="monthly", amount_usd=69, paid_at=self.now - timedelta(days=60))
        m = metrics.build(30)
        self.assertEqual((m["cash"]["collected"], m["cash"]["payments"]), (69.0, 1))

    def test_trial_conversion_counts_trials_that_ended_and_later_paid(self):
        paid = self.customer("tp@x.example", self.basic, "monthly")
        Subscription.objects.filter(organization=paid).update(trial_end=self.now - timedelta(days=3))
        lost = self.customer("tl@x.example", self.basic, "monthly", status="trialing", days_left=-2)
        Subscription.objects.filter(organization=lost).update(trial_end=self.now - timedelta(days=2))
        m = metrics.build(30)
        self.assertEqual((m["trials"]["ended"], m["trials"]["converted"]), (2, 1))

    def test_did_not_renew_counts_paid_periods_that_ended_without_a_new_payment(self):
        self.customer("keep@x.example", self.basic, "monthly", days_left=10)
        self.customer("gone@x.example", self.basic, "monthly", days_left=-5)
        m = metrics.build(30)
        self.assertEqual((m["renewals"]["had_access_at_start"], m["renewals"]["did_not_renew"]), (2, 1))

    def test_range_is_clamped_to_known_values(self):
        self.assertEqual(metrics.clamp_days("30"), 30)
        self.assertEqual(metrics.clamp_days("9999"), 30)
        self.assertEqual(metrics.clamp_days("abc"), 30)
        self.assertEqual(metrics.clamp_days("90"), 90)


class OverviewApiTest(TestCase):
    def setUp(self):
        self.staff = user("st@x.example", is_staff=True)
        self.c = APIClient(); self.c.force_authenticate(self.staff)

    def test_requires_staff(self):
        r = APIClient(); r.force_authenticate(user("n@x.example"))
        self.assertEqual(r.get("/api/admin/overview/").status_code, 403)

    def test_returns_metrics_and_keeps_legacy_keys(self):
        d = self.c.get("/api/admin/overview/?days=90").json()
        self.assertEqual(d["days"], 90)
        self.assertEqual(d["mrr"], d["paying"]["mrr"])
        self.assertIn("subscriptions_by_plan", d)
        self.assertIn("notes", d)

    def test_csv_export(self):
        r = self.c.get("/api/admin/overview/?days=30&export=csv")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r["Content-Type"], "text/csv")
        body = r.content.decode()
        self.assertTrue(body.startswith("metric,value"))
        self.assertIn("paying.mrr", body)
        self.assertIn("cash.collected", body)
