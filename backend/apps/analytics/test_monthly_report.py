from datetime import datetime, timedelta, timezone as dt_tz

from django.contrib.auth import get_user_model
from django.core import mail
from django.core.management import call_command
from django.test import TestCase
from rest_framework.test import APIClient

from apps.analytics import weekly_report as wr
from apps.analytics.test_weekly_report import make_events
from apps.notifications.models import ReportDelivery
from apps.organizations.models import create_workspace
from apps.traffic.models import TrafficEvent
from apps.websites.models import Website


class MonthWindowTest(TestCase):
    def test_previous_full_calendar_month(self):
        s, e = wr.month_window(datetime(2026, 12, 14, 9, tzinfo=dt_tz.utc))
        self.assertEqual((s.date().isoformat(), e.date().isoformat()), ("2026-11-01", "2026-12-01"))

    def test_january_rolls_back_to_december(self):
        s, e = wr.month_window(datetime(2027, 1, 1, 8, tzinfo=dt_tz.utc))
        self.assertEqual((s.date().isoformat(), e.date().isoformat()), ("2026-12-01", "2027-01-01"))


class MonthlyReportTest(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="m@r.example", email="m@r.example", password="x12345678")
        self.org = create_workspace(self.user, "Month Co")
        self.site = Website.objects.create(organization=self.org, name="s", domain="m.example")
        self.start, self.end = wr.month_window()
        self.mid = self.start + timedelta(days=3)

    def build(self):
        return wr.build_report(self.org.id, self.start, self.end, unit="month")

    def test_compares_with_previous_calendar_month_and_edges(self):
        make_events(self.site, self.mid, human=10)
        prev_start = (self.start - timedelta(days=1)).replace(day=1)
        make_events(self.site, prev_start + timedelta(days=2), human=5, bot=5)
        make_events(self.site, self.end + timedelta(hours=1), bot=9)       # next month: excluded
        r = self.build()
        self.assertEqual(r["this_week"]["events"], 10)
        self.assertEqual(r["last_week"]["quality"], 0.5)
        self.assertEqual(r["unit"], "month")

    def test_trend_buckets_cover_the_month(self):
        make_events(self.site, self.mid, human=4)
        make_events(self.site, self.end - timedelta(days=1), human=2, bot=2)
        r = self.build()
        self.assertEqual(sum(w["events"] for w in r["trend"]), 8)
        self.assertEqual(r["trend"][0]["start"], self.start.date().isoformat())

    def test_wording_is_monthly_and_still_honest(self):
        make_events(self.site, self.mid, human=8, bot=2)
        subject, body = wr.render(self.build(), self.user)
        self.assertIn("monthly traffic report", body)
        self.assertIn("first of each month", body)
        self.assertIn("Week by week", body)
        self.assertIn("not proof of fraud", body)
        self.assertNotIn("every Monday", body)
        self.assertNotIn("this week", subject)

    def test_unsubscribe_link_switches_off_only_the_monthly_report(self):
        make_events(self.site, self.mid, human=3)
        _, body = wr.render(self.build(), self.user)
        self.assertIn(wr.make_token(self.user, wr.MONTHLY_PREF_KEY), body)
        c = APIClient()
        r = c.get(f"/api/v1/reports/unsubscribe/?t={wr.make_token(self.user, wr.MONTHLY_PREF_KEY)}")
        self.assertEqual(r.status_code, 200)
        self.assertIn(b"monthly", r.content)
        self.user.refresh_from_db()
        self.assertFalse(wr.wants_report(self.user, wr.MONTHLY_PREF_KEY))
        self.assertTrue(wr.wants_report(self.user))        # weekly untouched


class SendMonthlyCommandTest(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="o@mo.example", email="o@mo.example", password="x12345678")
        self.org = create_workspace(self.user, "Send Mo Co")
        self.site = Website.objects.create(organization=self.org, name="s", domain="mo.example")
        start, _ = wr.month_window()
        make_events(self.site, start + timedelta(days=2), human=6, bot=2)

    def run_cmd(self, *a):
        call_command("send_monthly_reports", *a, verbosity=0)

    def test_sends_once_and_is_idempotent(self):
        self.run_cmd()
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("List-Unsubscribe", mail.outbox[0].extra_headers)
        self.assertIn(wr.make_token(self.user, wr.MONTHLY_PREF_KEY), mail.outbox[0].extra_headers["List-Unsubscribe"])
        self.run_cmd()
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(ReportDelivery.objects.filter(kind="monthly").count(), 1)

    def test_weekly_delivery_on_same_date_does_not_block_monthly(self):
        _, end = wr.month_window()
        ReportDelivery.objects.create(organization=self.org, user=self.user, period_end=end.date(), kind="weekly")
        self.run_cmd()
        self.assertEqual(len(mail.outbox), 1)

    def test_dry_run_sends_nothing(self):
        self.run_cmd("--dry-run")
        self.assertEqual(len(mail.outbox), 0)
        self.assertEqual(ReportDelivery.objects.count(), 0)

    def test_own_switch_and_master_switch_are_respected(self):
        for prefs in ({"monthly_report": False}, {"email": False}):
            self.user.notification_prefs = prefs
            self.user.save()
            self.run_cmd()
        self.assertEqual(len(mail.outbox), 0)

    def test_weekly_opt_out_does_not_stop_monthly(self):
        self.user.notification_prefs = {"weekly_report": False}
        self.user.save()
        self.run_cmd()
        self.assertEqual(len(mail.outbox), 1)

    def test_no_traffic_no_email(self):
        TrafficEvent.objects.all().delete()
        self.run_cmd()
        self.assertEqual(len(mail.outbox), 0)
