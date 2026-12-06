from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core import mail
from django.core.management import call_command
from django.test import TestCase
from rest_framework.test import APIClient

from apps.analytics import weekly_report as wr
from apps.notifications.models import ReportDelivery
from apps.organizations.models import create_workspace
from apps.traffic.models import Session, TrafficEvent, Visitor
from apps.websites.models import Website


def make_events(site, when, human=0, bot=0, crawler=0, would=0, paid_bot=0):
    n = 0

    def add(cls, signals=(), would_action="", paid=False):
        nonlocal n
        n += 1
        v = Visitor.objects.create(website=site, visitor_id=f"v{when.timestamp()}{n}")
        s = Session.objects.create(website=site, visitor=v, session_id=f"s{when.timestamp()}{n}",
                                   utm_source="adnet" if cls != "human" else "google", is_paid_click=paid)
        TrafficEvent.objects.create(website=site, visitor=v, session=s, classification=cls,
                                    signals=list(signals), would_action=would_action, created_at=when)

    for _ in range(human): add("human")
    for _ in range(bot): add("bot")
    for _ in range(crawler): add("suspicious", signals=["verified_crawler"])
    for _ in range(would): add("bot", would_action="block")
    for _ in range(paid_bot): add("bot", paid=True)


class WeeklyReportTest(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="o@r.example", email="o@r.example", password="x12345678")
        self.org = create_workspace(self.user, "Report Co")
        self.site = Website.objects.create(organization=self.org, name="s", domain="r.example")
        self.start, self.end = wr.week_window()
        self.mid = self.start + timedelta(days=2)

    def test_counts_exclude_verified_crawlers_like_the_dashboard(self):
        make_events(self.site, self.mid, human=8, bot=2, crawler=5)
        r = wr.build_report(self.org.id, self.start, self.end)
        self.assertEqual(r["this_week"]["events"], 10)
        self.assertEqual(r["this_week"]["flagged"], 2)
        self.assertEqual(r["this_week"]["quality"], 0.8)

    def test_week_on_week_and_window_edges(self):
        make_events(self.site, self.mid, human=10)
        make_events(self.site, self.start - timedelta(days=2), human=5, bot=5)   # last week
        make_events(self.site, self.end + timedelta(hours=1), bot=9)             # not yet in the window
        r = wr.build_report(self.org.id, self.start, self.end)
        self.assertEqual(r["this_week"]["events"], 10)
        self.assertEqual(r["last_week"]["quality"], 0.5)

    def test_exposure_needs_cpc_and_is_labelled_an_estimate(self):
        make_events(self.site, self.mid, human=4, paid_bot=3)
        self.assertIsNone(wr.build_report(self.org.id, self.start, self.end)["estimated_exposure"])
        self.org.avg_cpc = "2.00"
        self.org.save()
        r = wr.build_report(self.org.id, self.start, self.end)
        self.assertEqual(r["estimated_exposure"], 6.0)
        subject, body = wr.render(r, self.user)
        self.assertIn("estimate", body.lower())
        self.assertNotIn("saved", body.lower())
        self.assertNotIn("recovered money", body.lower())

    def test_monitor_site_reports_would_have_not_blocked(self):
        self.site.protection_mode = "monitor"
        self.site.save()
        make_events(self.site, self.mid, human=5, would=3)
        r = wr.build_report(self.org.id, self.start, self.end)
        self.assertEqual(r["this_week"]["would_have_acted"], 3)
        self.assertEqual(r["this_week"]["blocked"], 0)
        self.assertTrue(any("monitor-only" in x for x in r["recommendations"]))
        _, body = wr.render(r, self.user)
        self.assertIn("would have been", body)

    def test_html_in_names_is_escaped(self):
        self.org.name = "<img src=x onerror=1>"
        self.org.save()
        make_events(self.site, self.mid, human=2)
        _, body = wr.render(wr.build_report(self.org.id, self.start, self.end), self.user)
        self.assertNotIn("<img", body)


class SendCommandTest(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="o@s.example", email="o@s.example", password="x12345678")
        self.org = create_workspace(self.user, "Send Co")
        self.site = Website.objects.create(organization=self.org, name="s", domain="s.example")
        start, _ = wr.week_window()
        make_events(self.site, start + timedelta(days=1), human=6, bot=2)

    def run_cmd(self, *a):
        call_command("send_weekly_reports", *a, verbosity=0)

    def test_sends_once_and_is_idempotent(self):
        self.run_cmd()
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["o@s.example"])
        self.assertIn("List-Unsubscribe", mail.outbox[0].extra_headers)
        self.run_cmd()
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(ReportDelivery.objects.count(), 1)

    def test_dry_run_sends_nothing(self):
        self.run_cmd("--dry-run")
        self.assertEqual(len(mail.outbox), 0)
        self.assertEqual(ReportDelivery.objects.count(), 0)

    def test_opt_outs_are_respected(self):
        for prefs in ({"weekly_report": False}, {"email": False}):
            self.user.notification_prefs = prefs
            self.user.save()
            self.run_cmd()
        self.assertEqual(len(mail.outbox), 0)

    def test_no_traffic_no_email(self):
        TrafficEvent.objects.all().delete()
        self.run_cmd()
        self.assertEqual(len(mail.outbox), 0)

    def test_unsubscribe_link_works_without_login_and_rejects_junk(self):
        c = APIClient()
        r = c.get(f"/api/v1/reports/unsubscribe/?t={wr.make_token(self.user)}")
        self.assertEqual(r.status_code, 200)
        self.user.refresh_from_db()
        self.assertFalse(wr.wants_report(self.user))
        self.assertEqual(c.get("/api/v1/reports/unsubscribe/?t=junk").status_code, 400)
        self.run_cmd()
        self.assertEqual(len(mail.outbox), 0)


class EndpointTest(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="a@e.example", email="a@e.example", password="x12345678")
        self.other = get_user_model().objects.create_user(
            username="b@e.example", email="b@e.example", password="x12345678")
        self.org = create_workspace(self.user, "A Co")
        self.other_org = create_workspace(self.other, "B Co")
        self.c = APIClient()
        self.c.force_authenticate(self.user)

    def test_member_gets_report_and_cannot_read_another_workspace(self):
        self.assertEqual(self.c.get(f"/api/analytics/weekly-report/?organization={self.org.id}").status_code, 200)
        self.assertEqual(self.c.get(f"/api/analytics/weekly-report/?organization={self.other_org.id}").status_code, 404)
        self.assertEqual(self.c.get("/api/analytics/weekly-report/").status_code, 400)

    def test_test_email_goes_only_to_the_caller(self):
        r = self.c.post("/api/analytics/weekly-report/", {"organization": self.org.id}, format="json")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(mail.outbox[0].to, ["a@e.example"])
