from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core import mail
from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from apps.analytics import weekly_report as wr
from apps.notifications import alerts
from apps.notifications.models import AlertEmail, Notification, TrafficAlert
from apps.organizations.models import create_workspace
from apps.traffic.models import Session, TrafficEvent, Visitor
from apps.websites.models import Website

_n = 0


def add(site, when, cls="human", ip="198.51.100.1", signals=(), source=""):
    global _n
    _n += 1
    v = Visitor.objects.create(website=site, visitor_id=f"v{_n}")
    s = Session.objects.create(website=site, visitor=v, session_id=f"s{_n}", utm_source=source)
    TrafficEvent.objects.create(website=site, visitor=v, session=s, classification=cls, ip=ip,
                                signals=list(signals), created_at=when)


class AlertBase(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="o@a.example", email="o@a.example", password="x12345678")
        self.org = create_workspace(self.user, "Alert Co")
        self.site = Website.objects.create(organization=self.org, name="s", domain="a.example")
        self.now = timezone.now()

    def recent(self, n, cls, **kw):
        for i in range(n):
            add(self.site, self.now - timedelta(minutes=5 + i % 40), cls, **kw)

    def kinds(self):
        return {a["kind"] for a in alerts.detect(self.org.id, self.now)}


class DetectionTest(AlertBase):
    def test_quiet_normal_traffic_raises_nothing(self):
        self.recent(50, "human")
        self.recent(3, "bot", ip="203.0.113.9")
        self.assertEqual(self.kinds(), set())

    def test_spike_needs_volume_share_and_to_beat_the_norm(self):
        self.recent(30, "bot", ip=None, source="adnet")
        self.recent(20, "human")
        self.assertIn(TrafficAlert.SPIKE, self.kinds())
        a = next(x for x in alerts.detect(self.org.id, self.now) if x["kind"] == TrafficAlert.SPIKE)
        self.assertEqual(a["details"]["sources"][0]["source"], "adnet")

    def test_a_workspace_that_is_always_noisy_does_not_alert(self):
        # ~11 flagged an hour all week: 30 this hour is not 3x that norm, so it is not news.
        for h in range(2, 160):
            for _ in range(12):
                add(self.site, self.now - timedelta(hours=h, minutes=3), "bot", ip=None)
        self.recent(30, "bot", ip=None)
        self.recent(40, "human")
        self.assertNotIn(TrafficAlert.SPIKE, self.kinds())

    def test_too_few_flagged_visits_is_not_a_spike(self):
        self.recent(10, "bot", ip=None)
        self.assertNotIn(TrafficAlert.SPIKE, self.kinds())

    def test_verified_crawlers_never_count(self):
        self.recent(60, "suspicious", signals=["verified_crawler"], ip=None)
        self.assertEqual(self.kinds(), set())

    def test_quality_drop_needs_enough_traffic_both_sides(self):
        for i in range(600):                                   # healthy week
            add(self.site, self.now - timedelta(days=2, minutes=i), "human", ip=None)
        for i in range(250):                                   # bad day
            add(self.site, self.now - timedelta(minutes=70 + i), "bot" if i % 2 else "human", ip=None)
        self.assertIn(TrafficAlert.QUALITY, self.kinds())

    def test_thin_baseline_is_not_enough_to_call_a_drop(self):
        for i in range(50):
            add(self.site, self.now - timedelta(days=2, minutes=i), "human", ip=None)
        for i in range(250):
            add(self.site, self.now - timedelta(minutes=70 + i), "bot", ip=None)
        self.assertNotIn(TrafficAlert.QUALITY, self.kinds())

    def test_single_ip_alert_warns_about_shared_addresses(self):
        for i in range(35):
            add(self.site, self.now - timedelta(minutes=1 + i % 50), "bot", ip="203.0.113.7")
        a = next(x for x in alerts.detect(self.org.id, self.now) if x["kind"] == TrafficAlert.IP)
        self.assertEqual(a["key"], "203.0.113.7")
        self.assertIn("shar", a["message"])
        self.assertNotIn("fraud", a["message"].lower())


class DeliveryTest(AlertBase):
    def spike(self):
        self.recent(40, "bot", ip=None)
        self.recent(10, "human")

    def run_cmd(self, *a):
        call_command("check_traffic_alerts", *a, verbosity=0)

    def test_alert_lands_in_feed_and_inbox_once(self):
        self.spike()
        self.run_cmd()
        self.assertEqual(TrafficAlert.objects.count(), 1)
        self.assertEqual(Notification.objects.filter(title="Suspicious traffic spike").count(), 1)
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("List-Unsubscribe", mail.outbox[0].extra_headers)
        self.run_cmd()                      # cooldown
        self.assertEqual(TrafficAlert.objects.count(), 1)
        self.assertEqual(len(mail.outbox), 1)

    def test_cooldown_expires(self):
        self.spike()
        self.run_cmd()
        TrafficAlert.objects.update(created_at=timezone.now() - timedelta(hours=7))
        AlertEmail.objects.update(sent_at=timezone.now() - timedelta(hours=7))
        self.run_cmd()
        self.assertEqual(TrafficAlert.objects.count(), 2)

    def test_daily_frequency_limits_emails_but_not_the_feed(self):
        self.user.notification_prefs = {"alert_frequency": "daily"}
        self.user.save()
        AlertEmail.objects.create(organization=self.org, user=self.user)   # one went out just now
        self.spike()
        self.run_cmd()
        self.assertEqual(Notification.objects.count(), 1)
        self.assertEqual(len(mail.outbox), 0)

    def test_opt_outs(self):
        self.spike()
        for prefs in ({"high_risk": False}, {"email": False}):
            self.user.notification_prefs = prefs
            self.user.save()
            TrafficAlert.objects.all().delete()
            self.run_cmd()
        self.assertEqual(len(mail.outbox), 0)
        self.assertEqual(Notification.objects.count(), 2)                  # feed still told

    def test_dry_run_records_and_sends_nothing(self):
        self.spike()
        self.run_cmd("--dry-run")
        self.assertEqual((TrafficAlert.objects.count(), len(mail.outbox), Notification.objects.count()), (0, 0, 0))

    def test_html_in_workspace_name_is_escaped(self):
        self.org.name = "<script>x</script>"
        self.org.save()
        self.spike()
        self.run_cmd()
        self.assertNotIn("<script>", mail.outbox[0].alternatives[0][0])

    def test_alert_unsubscribe_link_turns_off_alerts_not_the_weekly_report(self):
        c = APIClient()
        r = c.get(f"/api/v1/reports/unsubscribe/?t={wr.make_token(self.user, 'high_risk')}")
        self.assertEqual(r.status_code, 200)
        self.user.refresh_from_db()
        self.assertFalse(alerts.wants_alerts(self.user))
        self.assertTrue(wr.wants_report(self.user))
        # an old weekly-report token (no pref inside) still means the weekly report
        from django.core import signing
        old = signing.dumps({"u": self.user.pk}, salt=wr.SALT)
        c.get(f"/api/v1/reports/unsubscribe/?t={old}")
        self.user.refresh_from_db()
        self.assertFalse(wr.wants_report(self.user))
