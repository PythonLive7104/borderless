from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from apps.organizations.models import create_workspace
from apps.traffic.models import FalsePositiveReport, Session, TrafficEvent, Visitor
from apps.websites.models import Website


def make_event(site, tag="1"):
    v = Visitor.objects.create(website=site, visitor_id=f"v{tag}")
    s = Session.objects.create(website=site, visitor=v, session_id=f"s{tag}")
    return TrafficEvent.objects.create(
        website=site, visitor=v, session=s, ip="203.0.113.7", risk_score=62,
        classification="suspicious", action="review", signals=["proxy_detected"],
        created_at=timezone.now())


class FalsePositiveReportTest(TestCase):
    def setUp(self):
        User = get_user_model()
        self.user = User.objects.create_user(username="a@x.example", email="a@x.example", password="x12345678")
        self.other = User.objects.create_user(username="b@x.example", email="b@x.example", password="x12345678")
        self.org = create_workspace(self.user, "A")
        self.site = Website.objects.create(organization=self.org, name="s", domain="a.example")
        self.event = make_event(self.site)
        self.c = APIClient()
        self.c.force_authenticate(self.user)
        self.url = f"/api/analytics/events/{self.event.pk}/report/"

    def test_report_snapshots_the_event_and_changes_nothing_else(self):
        r = self.c.post(self.url, {"note": "my colleague"}, format="json")
        self.assertEqual(r.status_code, 201)
        rep = FalsePositiveReport.objects.get()
        self.assertEqual((rep.risk_score, rep.signals, rep.note), (62, ["proxy_detected"], "my colleague"))
        self.event.refresh_from_db()
        self.assertEqual((self.event.risk_score, self.event.classification, self.event.action),
                         (62, "suspicious", "review"))

    def test_idempotent_per_user(self):
        self.c.post(self.url, {}, format="json")
        r = self.c.post(self.url, {}, format="json")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(FalsePositiveReport.objects.count(), 1)

    def test_cannot_report_another_workspaces_event(self):
        o = APIClient(); o.force_authenticate(self.other)
        self.assertEqual(o.post(self.url, {}, format="json").status_code, 404)
        self.assertEqual(FalsePositiveReport.objects.count(), 0)

    def test_requires_login(self):
        self.assertIn(APIClient().post(self.url, {}, format="json").status_code, (401, 403))
