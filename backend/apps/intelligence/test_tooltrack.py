from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient

from apps.billing.models import Plan, Subscription
from apps.organizations.models import create_workspace

from .models import ToolDailyStat
from .tooltrack import TOOLS, record

URL = "/api/v1/tool-events/"
LEAK = "ad-budget-leakage-calculator"


def user(email, **kw):
    return get_user_model().objects.create_user(username=email, email=email, password="x12345678", **kw)


class CounterTest(TestCase):
    def test_views_and_completions_are_counted_per_tool_per_day(self):
        c = APIClient()
        for ev in ("view", "view", "complete"):
            self.assertEqual(c.post(URL, {"tool": LEAK, "event": ev}, format="json").status_code, 204)
        s = ToolDailyStat.objects.get(tool=LEAK)
        self.assertEqual((s.views, s.completions), (2, 1))
        self.assertEqual(ToolDailyStat.objects.count(), 1)       # one row for the day

    def test_unknown_tools_and_events_are_ignored_but_never_error(self):
        c = APIClient()
        self.assertEqual(c.post(URL, {"tool": "made-up", "event": "view"}, format="json").status_code, 204)
        self.assertEqual(c.post(URL, {"tool": LEAK, "event": "hack"}, format="json").status_code, 204)
        self.assertEqual(c.post(URL, {}, format="json").status_code, 204)
        self.assertEqual(ToolDailyStat.objects.count(), 0)

    def test_an_over_limit_client_is_dropped_silently(self):
        with patch("apps.intelligence.tooltrack._limited", return_value=True):
            self.assertEqual(APIClient().post(URL, {"tool": LEAK, "event": "view"}, format="json").status_code, 204)
        self.assertEqual(ToolDailyStat.objects.count(), 0)

    def test_nothing_identifying_is_stored(self):
        fields = {f.name for f in ToolDailyStat._meta.get_fields()}
        self.assertEqual(fields, {"id", "tool", "day", "views", "completions"})

    def test_every_tool_slug_is_recordable(self):
        for t in TOOLS:
            self.assertTrue(record(t, "view"))


class AdminToolsTest(TestCase):
    def setUp(self):
        self.staff = user("staff@x.example", is_staff=True)
        self.c = APIClient(); self.c.force_authenticate(self.staff)
        Plan.objects.get_or_create(slug="basic", defaults=dict(
            name="Basic", price=25, price_monthly=69, price_yearly=690, monthly_events=100000, sort=1))

    def _signup(self, email, landing, status=None):
        u = user(email)
        u.attribution = {"landing_path": landing}
        u.save(update_fields=["attribution"])
        org = create_workspace(u, "W")
        if status:
            Subscription.objects.filter(organization=org).update(
                status=status, plan=Plan.objects.get(slug="basic"))
        return u

    def row(self, tool):
        data = self.c.get("/api/admin/tools/?days=30").json()
        return next(r for r in data["tools"] if r["tool"] == tool)

    def test_requires_staff(self):
        r = APIClient(); r.force_authenticate(user("n@x.example"))
        self.assertEqual(r.get("/api/admin/tools/").status_code, 403)

    def test_totals_come_from_the_counters(self):
        record(LEAK, "view"); record(LEAK, "view"); record(LEAK, "complete")
        r = self.row(LEAK)
        self.assertEqual((r["views"], r["completions"]), (2, 1))

    def test_signups_are_credited_to_the_first_touch_tool_only(self):
        self._signup("a@x.example", f"/tools/{LEAK}")
        self._signup("b@x.example", f"/tools/{LEAK}/?utm_source=x")
        self._signup("c@x.example", "/pricing")                 # not a tool
        self._signup("d@x.example", "/bot-check")
        self.assertEqual(self.row(LEAK)["signups"], 2)
        self.assertEqual(self.row("bot-check")["signups"], 1)

    def test_only_active_subscriptions_count_as_paying(self):
        self._signup("paid@x.example", f"/tools/{LEAK}", status="active")
        self._signup("trial@x.example", f"/tools/{LEAK}", status="trialing")
        r = self.row(LEAK)
        self.assertEqual((r["signups"], r["paying"]), (2, 1))
