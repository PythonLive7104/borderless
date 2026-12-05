"""Wallet auto-renew and the expiry email.

The rules worth pinning: auto-renew is opt-in; it spends only a balance that
covers the WHOLE period; it never earns anyone referral credit; running the job
twice does nothing; and an expiry email goes out once per expiry, never to
someone who cancelled or who was just renewed.
"""
from datetime import timedelta
from io import StringIO
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core import mail
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from apps.billing import renewals
from apps.billing.models import Plan, Subscription
from apps.organizations.models import create_workspace
from apps.referrals.models import CreditEntry, wallet_for
from apps.referrals.service import credit

U = get_user_model()


def _fund(user, cents):
    credit(user, cents, kind=CreditEntry.Kind.TOPUP)


@patch("apps.billing.views.restore_org")
class RenewalTest(TestCase):
    def setUp(self):
        self.user = U.objects.create_user(username="r@x.com", email="r@x.com", password="x")
        self.org = create_workspace(self.user, "Renew Co")
        self.plan = Plan.objects.get(slug="basic")          # $69 monthly
        self.sub = Subscription.objects.get(organization=self.org)
        self.sub.plan = self.plan
        self.sub.status = Subscription.Status.ACTIVE
        self.sub.interval = "monthly"
        self.sub.period_end = timezone.now() + timedelta(hours=6)
        self.sub.auto_renew = True
        self.sub.save()

    def _run(self, *a):
        call_command("process_renewals", *a, stdout=StringIO())

    def test_off_by_default_nothing_renews(self, _):
        self.sub.auto_renew = False
        self.sub.save()
        _fund(self.user, 10_000)
        self._run("--no-email")
        self.assertEqual(wallet_for(self.user).balance_cents, 10_000)

    def test_renews_from_wallet_when_it_covers_the_period(self, _):
        _fund(self.user, 10_000)
        before = self.sub.period_end
        self._run("--no-email")
        self.sub.refresh_from_db()
        self.assertGreater(self.sub.period_end, before + timedelta(days=29))
        self.assertEqual(wallet_for(self.user).balance_cents, 10_000 - 6900)

    def test_short_balance_charges_nothing(self, _):
        _fund(self.user, 6899)
        before = self.sub.period_end
        self._run("--no-email")
        self.sub.refresh_from_db()
        self.assertEqual(self.sub.period_end, before)
        self.assertEqual(wallet_for(self.user).balance_cents, 6899)

    def test_not_due_yet_is_left_alone(self, _):
        self.sub.period_end = timezone.now() + timedelta(days=3)
        self.sub.save()
        _fund(self.user, 10_000)
        self._run("--no-email")
        self.assertEqual(wallet_for(self.user).balance_cents, 10_000)

    def test_running_twice_renews_once(self, _):
        _fund(self.user, 20_000)
        self._run("--no-email")
        self._run("--no-email")
        self.assertEqual(wallet_for(self.user).balance_cents, 20_000 - 6900)

    def test_a_renewal_earns_the_referrer_nothing(self, _):
        from apps.referrals.service import attach_referral
        referrer = U.objects.create_user(username="ref@x.com", email="ref@x.com", password="x")
        attach_referral(self.user, wallet_for(referrer).code)
        _fund(self.user, 10_000)
        self._run("--no-email")
        self.assertEqual(wallet_for(referrer).balance_cents, 0)

    def test_renewed_workspace_gets_a_receipt_not_an_expiry_email(self, _):
        self.sub.period_end = timezone.now() - timedelta(hours=1)   # already lapsed
        self.sub.save()
        _fund(self.user, 10_000)
        self._run()
        subjects = [m.subject for m in mail.outbox]
        self.assertTrue(any("was renewed" in s for s in subjects), subjects)
        self.assertFalse(any("expired" in s for s in subjects), subjects)

    def test_wallet_balance_is_never_spent_by_a_plan_that_is_not_active(self, _):
        self.sub.status = Subscription.Status.CANCELED
        self.sub.save()
        _fund(self.user, 10_000)
        self._run("--no-email")
        self.assertEqual(wallet_for(self.user).balance_cents, 10_000)


class ExpiryEmailTest(TestCase):
    def setUp(self):
        self.user = U.objects.create_user(username="e@x.com", email="e@x.com", password="x")
        self.org = create_workspace(self.user, "Expire Co")
        self.sub = Subscription.objects.get(organization=self.org)
        self.sub.plan = Plan.objects.get(slug="plus")
        self.sub.status = Subscription.Status.ACTIVE
        self.sub.interval = "monthly"
        self.sub.period_end = timezone.now() - timedelta(days=1)
        self.sub.save()
        mail.outbox.clear()

    def _run(self, *a):
        call_command("process_renewals", *a, stdout=StringIO())

    def test_sends_one_branded_html_email_on_expiry(self):
        self._run()
        self.assertEqual(len(mail.outbox), 1)
        m = mail.outbox[0]
        self.assertIn("Plus plan has expired", m.subject)
        self.assertEqual(m.to, ["e@x.com"])
        html = m.alternatives[0][0]
        self.assertIn("Renew now", html)
        self.assertIn("/dashboard/billing", html)
        self.assertIn("Expire Co", html)

    def test_only_sent_once_per_expiry(self):
        self._run()
        self._run()
        self.assertEqual(len(mail.outbox), 1)

    def test_a_later_lapse_gets_a_fresh_notice(self):
        self._run()
        self.sub.refresh_from_db()
        self.sub.period_end = timezone.now() - timedelta(hours=2)
        self.sub.save()
        self._run()
        self.assertEqual(len(mail.outbox), 2)

    def test_cancelled_subscriptions_are_not_nagged(self):
        self.sub.status = Subscription.Status.CANCELED
        self.sub.save()
        self._run()
        self.assertEqual(len(mail.outbox), 0)

    def test_long_expired_plans_are_not_emailed(self):
        self.sub.period_end = timezone.now() - timedelta(days=30)
        self.sub.save()
        self._run()
        self.assertEqual(len(mail.outbox), 0)

    def test_still_active_plans_are_not_emailed(self):
        self.sub.period_end = timezone.now() + timedelta(days=5)
        self.sub.save()
        self._run()
        self.assertEqual(len(mail.outbox), 0)

    def test_dry_run_sends_nothing_and_records_nothing(self):
        self._run("--dry-run")
        self.assertEqual(len(mail.outbox), 0)
        self.sub.refresh_from_db()
        self.assertIsNone(self.sub.expiry_notice_for)

    def test_trial_gets_trial_wording(self):
        self.sub.status = Subscription.Status.TRIALING
        self.sub.trial_end = timezone.now() - timedelta(days=1)
        self.sub.save()
        self._run()
        self.assertIn("trial has ended", mail.outbox[0].subject)

    def test_mentions_a_wallet_that_covers_renewal(self):
        _fund(self.user, 50_000)
        self._run()
        self.assertIn("in your wallet", mail.outbox[0].alternatives[0][0])


@patch("apps.billing.views.restore_org")
@override_settings(PRIVATE_DOMAIN_PRICE=15)
class DomainAutoRenewTest(TestCase):
    def setUp(self):
        from apps.links.models import ShortDomain
        self.user = U.objects.create_user(username="d@x.com", email="d@x.com", password="x")
        self.org = create_workspace(self.user, "Domain Co")
        sub = Subscription.objects.get(organization=self.org)
        sub.plan = Plan.objects.get(slug="basic")
        sub.status = Subscription.Status.ACTIVE
        sub.interval = "monthly"
        sub.period_end = timezone.now() + timedelta(days=20)
        sub.save()
        self.dom = ShortDomain.objects.create(
            host="own.cc", organization=self.org, is_shared=False,
            private_until=timezone.now() + timedelta(days=2), auto_renew=True)

    def _run(self):
        call_command("process_renewals", "--no-email", stdout=StringIO())

    def test_renews_a_year_from_the_wallet(self, _):
        _fund(self.user, 5000)
        before = self.dom.private_until
        self._run()
        self.dom.refresh_from_db()
        self.assertGreater(self.dom.private_until, before + timedelta(days=364))
        self.assertEqual(wallet_for(self.user).balance_cents, 5000 - 1500)

    def test_off_means_off(self, _):
        self.dom.auto_renew = False
        self.dom.save()
        _fund(self.user, 5000)
        self._run()
        self.assertEqual(wallet_for(self.user).balance_cents, 5000)

    def test_short_balance_charges_nothing(self, _):
        _fund(self.user, 1499)
        self._run()
        self.assertEqual(wallet_for(self.user).balance_cents, 1499)

    def test_not_renewed_when_the_plan_has_lapsed(self, _):
        sub = Subscription.objects.get(organization=self.org)
        sub.period_end = timezone.now() - timedelta(days=1)
        sub.save()
        _fund(self.user, 5000)
        self._run()
        self.assertEqual(wallet_for(self.user).balance_cents, 5000)


class AutoRenewToggleApiTest(TestCase):
    def setUp(self):
        self.owner = U.objects.create_user(username="o@x.com", email="o@x.com", password="x")
        self.org = create_workspace(self.owner, "Toggle Co")
        self.c = APIClient()
        self.c.force_authenticate(user=self.owner)

    def test_owner_can_switch_it_on_and_off(self):
        r = self.c.post("/api/billing/auto-renew/", {"organization": self.org.id, "enabled": True}, format="json")
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.data["auto_renew"])
        r = self.c.post("/api/billing/auto-renew/", {"organization": self.org.id, "enabled": False}, format="json")
        self.assertFalse(r.data["auto_renew"])

    def test_default_is_off(self):
        r = self.c.get(f"/api/billing/subscription/?organization={self.org.id}")
        self.assertFalse(r.data["auto_renew"])

    def test_value_must_be_a_real_boolean(self):
        r = self.c.post("/api/billing/auto-renew/", {"organization": self.org.id, "enabled": "yes"}, format="json")
        self.assertEqual(r.status_code, 400)

    def test_an_analyst_cannot_change_it(self):
        from apps.organizations.models import OrganizationMember, Role
        a = U.objects.create_user(username="a@x.com", email="a@x.com", password="x")
        OrganizationMember.objects.create(organization=self.org, user=a, role=Role.ANALYST)
        c = APIClient(); c.force_authenticate(user=a)
        r = c.post("/api/billing/auto-renew/", {"organization": self.org.id, "enabled": True}, format="json")
        self.assertEqual(r.status_code, 403)
