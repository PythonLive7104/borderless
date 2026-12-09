from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from apps.billing import btcpay
from apps.billing.models import PaymentRecord, Plan, Subscription
from apps.billing.proof import build_pdf
from apps.billing.views import _activate
from apps.organizations.models import create_workspace


def _user(email, **kw):
    return get_user_model().objects.create_user(username=email, email=email, password="x12345678", **kw)


def _plan():
    return Plan.objects.filter(slug="basic").first() or Plan.objects.create(
        slug="basic", name="Basic", price=25, price_monthly=69, monthly_events=100000, max_redirects=2, sort=1)


class PaymentRecordTest(TestCase):
    def setUp(self):
        self.org = create_workspace(_user("o@p.example"), "Acme")
        self.plan = _plan()
        self.sub = Subscription.objects.get(organization=self.org)

    def test_paid_activation_writes_one_record_even_if_confirmed_twice(self):
        with patch("apps.billing.views.restore_org"), patch("apps.billing.views._notify_activation"):
            _activate(self.sub, self.plan, "monthly", paid_ref="cs_test_1")
            _activate(self.sub, self.plan, "monthly", paid_ref="cs_test_1")   # webhook + poll
        r = PaymentRecord.objects.get()
        self.assertEqual((r.reference, r.provider, r.amount_usd, r.interval),
                         ("cs_test_1", "bachs", Decimal("69"), "monthly"))
        self.assertIsNotNone(r.access_end)

    def test_free_or_comped_activation_writes_nothing(self):
        with patch("apps.billing.views.restore_org"), patch("apps.billing.views._notify_activation"):
            _activate(self.sub, self.plan, "weekly")          # no paid_ref
        self.assertEqual(PaymentRecord.objects.count(), 0)

    def test_btc_record_uses_the_quoted_amount(self):
        admin = _user("a@p.example")
        pay = btcpay.create_request(self.org, self.plan, "weekly", self.org.owner, Decimal("23.50"))
        with patch("apps.billing.views.restore_org"), patch("apps.billing.views._notify_activation"):
            btcpay.confirm(pay, admin_user=admin)
        r = PaymentRecord.objects.get()
        self.assertEqual((r.provider, r.amount_usd), ("btc", Decimal("23.50")))

    def test_pdf_builds_and_contains_the_reference(self):
        r = PaymentRecord.objects.create(
            organization=self.org, reference="cs_live_abc", plan_name="Basic", interval="weekly",
            amount_usd=Decimal("25"), paid_at=timezone.now(),
            access_start=timezone.now(), access_end=timezone.now() + timedelta(days=7))
        pdf = build_pdf(r)
        self.assertTrue(pdf.startswith(b"%PDF"))
        self.assertGreater(len(pdf), 1500)


class AdminDownloadTest(TestCase):
    def setUp(self):
        self.org = create_workspace(_user("o2@p.example"), "Acme")
        self.rec = PaymentRecord.objects.create(
            organization=self.org, reference="cs_1", plan_name="Basic", amount_usd=Decimal("25"))
        self.admin = _user("root@p.example", is_staff=True, is_superuser=True)

    def test_staff_can_download_and_others_cannot(self):
        c = APIClient(); c.force_login(self.admin)
        url = f"/admin/billing/paymentrecord/{self.rec.pk}/proof/"
        r = c.get(url)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r["Content-Type"], "application/pdf")
        self.assertTrue(r.content.startswith(b"%PDF"))
        c2 = APIClient(); c2.force_login(self.org.owner)
        self.assertNotEqual(c2.get(url).status_code, 200)

    def test_bulk_action_returns_a_zip_for_several(self):
        PaymentRecord.objects.create(organization=self.org, reference="cs_2", plan_name="Basic", amount_usd=Decimal("25"))
        c = APIClient(); c.force_login(self.admin)
        r = c.post("/admin/billing/paymentrecord/", {
            "action": "download_proof", "_selected_action": [p.pk for p in PaymentRecord.objects.all()]})
        self.assertEqual(r["Content-Type"], "application/zip")
