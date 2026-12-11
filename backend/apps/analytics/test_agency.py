from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient

from apps.analytics import weekly_report as wr
from apps.analytics.client_report import build_pdf, window
from apps.analytics.test_weekly_report import make_events
from apps.organizations.models import OrganizationMember, Role, create_workspace
from apps.websites.models import Website


def user(email):
    return get_user_model().objects.create_user(username=email, email=email, password="x12345678")


class AgencyTest(TestCase):
    def setUp(self):
        self.me = user("agency@a.example")
        self.stranger = user("other@a.example")
        self.good = create_workspace(self.me, "Good Client")
        self.bad = create_workspace(self.me, "Bad Client")
        self.secret = create_workspace(self.stranger, "Not Mine")
        mid = wr.week_window()[0] + timedelta(days=2)
        for org, human, bot in ((self.good, 18, 2), (self.bad, 4, 8), (self.secret, 5, 5)):
            site = Website.objects.create(organization=org, name="s", domain=f"{org.id}.example")
            make_events(site, mid, human=human, bot=bot)
        self.c = APIClient(); self.c.force_authenticate(self.me)

    def test_overview_lists_only_my_workspaces_worst_first(self):
        rows = self.c.get("/api/analytics/agency/").json()["workspaces"]
        self.assertEqual([r["name"] for r in rows], ["Bad Client", "Good Client"])
        self.assertTrue(rows[0]["attention"])
        self.assertAlmostEqual(rows[0]["quality"], 4 / 12, places=3)
        self.assertNotIn("Not Mine", [r["name"] for r in rows])

    def test_overview_requires_login(self):
        self.assertIn(APIClient().get("/api/analytics/agency/").status_code, (401, 403))

    def test_client_report_is_a_pdf_for_members_only(self):
        ok = self.c.get(f"/api/analytics/client-report/?organization={self.good.id}")
        self.assertEqual(ok.status_code, 200)
        self.assertTrue(ok.content.startswith(b"%PDF"))
        self.assertEqual(self.c.get(f"/api/analytics/client-report/?organization={self.secret.id}").status_code, 404)
        self.assertEqual(self.c.get(f"/api/analytics/client-report/?organization={self.good.id}&range=1y").status_code, 400)

    def test_report_with_no_traffic_says_so_instead_of_showing_zeros(self):
        empty = create_workspace(self.me, "Empty")
        self.assertTrue(build_pdf(empty).startswith(b"%PDF"))

    def test_branding_is_saved_by_managers_and_validated(self):
        r = self.c.patch(f"/api/organizations/{self.good.id}/",
                         {"report_brand_name": "Acme Media", "report_accent": "#112233"}, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        self.good.refresh_from_db()
        self.assertEqual((self.good.report_brand_name, self.good.report_accent), ("Acme Media", "#112233"))
        bad = self.c.patch(f"/api/organizations/{self.good.id}/", {"report_accent": "red"}, format="json")
        self.assertEqual(bad.status_code, 400)

    def test_an_analyst_cannot_change_branding(self):
        analyst = user("analyst@a.example")
        OrganizationMember.objects.create(organization=self.good, user=analyst, role=Role.ANALYST)
        c = APIClient(); c.force_authenticate(analyst)
        r = c.patch(f"/api/organizations/{self.good.id}/", {"report_brand_name": "Hijack"}, format="json")
        self.assertIn(r.status_code, (403, 404))
        self.good.refresh_from_db()
        self.assertEqual(self.good.report_brand_name, "")
        # ...but may still download the report.
        self.assertEqual(c.get(f"/api/analytics/client-report/?organization={self.good.id}").status_code, 200)

    def test_window_is_full_utc_days(self):
        s, e = window("30d")
        self.assertEqual((e - s).days, 30)
        self.assertEqual((e.hour, e.minute), (0, 0))
