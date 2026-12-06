from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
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
        self.assertEqual(public_stats.round_down(67), 60)

    def test_only_real_paying_customers_count(self):
        customer()                                   # counts
        customer(status="trialing")                  # trial
        customer(status="canceled")                  # cancelled
        customer(days=-1)                            # lapsed
        customer(staff=True)                         # our own staff
        self.assertEqual(public_stats.paying_customers_raw(), 1)

    def test_endpoint_is_public_and_exposes_only_the_rounded_number(self):
        for _ in range(12):
            customer()
        r = APIClient().get("/api/billing/public-stats/")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json(), {"paying_customers": 10})

    def test_endpoint_says_null_below_ten(self):
        for _ in range(3):
            customer()
        self.assertEqual(APIClient().get("/api/billing/public-stats/").json(), {"paying_customers": None})
