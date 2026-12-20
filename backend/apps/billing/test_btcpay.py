"""Direct Bitcoin payment, built around the ways a money flow goes wrong.

The one rule that must never break: **nothing activates a plan except an admin
confirming receipt.** So the tests check that starting a payment grants no
access, that confirming grants exactly the plan paid for, that confirming twice
doesn't activate (or pay a referrer) twice, that rejecting grants nothing, and
that the whole feature is invisible when no wallet is configured.
"""
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from apps.billing import btcpay
from apps.billing.models import BtcPayment, Plan, Subscription
from apps.organizations.models import OrganizationMember, Role, create_workspace
from django.utils import timezone
from apps.links.models import PrivateDomainPurchase, ShortDomain

ADDR = "1MTEV6vExwn42Jc2THTQk1ts4PyjVwrzmf"
ON = dict(BTC_PAYMENT_ADDRESS=ADDR)


def _user(email):
    return get_user_model().objects.create_user(
        username=email, email=email, password="testpass123")


def _plan():
    return Plan.objects.filter(slug="basic").first() or Plan.objects.create(
        slug="basic", name="Basic", price=25, monthly_events=100000,
        max_redirects=2, sort=1)


def _client(user):
    c = APIClient(); c.force_authenticate(user=user)
    return c


class FeatureFlagTest(TestCase):
    def test_off_when_no_address(self):
        with override_settings(BTC_PAYMENT_ADDRESS=""):
            self.assertFalse(btcpay.is_enabled())
            from apps.billing import payment_methods
            self.assertNotIn("bitcoin", payment_methods.available())

    @override_settings(**ON)
    def test_on_when_address_set(self):
        self.assertTrue(btcpay.is_enabled())
        self.assertEqual(btcpay.address(), ADDR)
        from apps.billing import payment_methods
        self.assertIn("bitcoin", payment_methods.available())


@override_settings(**ON)
class StartTest(TestCase):
    def setUp(self):
        self.org = create_workspace(_user("owner@btc.example"), "Acme")
        _plan()

    def test_starting_records_a_pending_payment_and_activates_nothing(self):
        r = _client(self.org.owner).post("/api/billing/btc/start/",
                                         {"organization": self.org.id, "plan": "basic",
                                          "interval": "weekly"}, format="json")
        self.assertEqual(r.status_code, 201, r.content)
        body = r.json()
        self.assertEqual(body["status"], "pending")
        self.assertEqual(body["address"], ADDR)

        # The crucial assertion: no access was granted.
        sub = Subscription.objects.get(organization=self.org)
        self.assertEqual(sub.status, Subscription.Status.TRIALING)
        self.assertEqual(BtcPayment.objects.filter(organization=self.org,
                                                   status="pending").count(), 1)

    def test_the_amount_includes_the_processing_fee(self):
        with override_settings(PAYMENT_FEE_PCT=5, PAYMENT_FEE_FIXED=1):
            r = _client(self.org.owner).post("/api/billing/btc/start/",
                                             {"organization": self.org.id, "plan": "basic",
                                              "interval": "weekly"}, format="json")
        # 25 + (25*5% + 1) = 25 + 2.25 = 27.25
        self.assertEqual(Decimal(r.json()["amount_usd"]), Decimal("27.25"))

    def test_an_analyst_cannot_start_a_payment(self):
        analyst = _user("analyst@btc.example")
        OrganizationMember.objects.create(organization=self.org, user=analyst, role=Role.ANALYST)
        r = _client(analyst).post("/api/billing/btc/start/",
                                  {"organization": self.org.id, "plan": "basic"}, format="json")
        self.assertEqual(r.status_code, 403)

    def test_a_stranger_cannot_start_for_someone_else(self):
        other = create_workspace(_user("other@btc.example"), "Other")
        r = _client(other.owner).post("/api/billing/btc/start/",
                                      {"organization": self.org.id, "plan": "basic"}, format="json")
        self.assertEqual(r.status_code, 403)

    def test_start_404s_when_the_wallet_is_unset(self):
        with override_settings(BTC_PAYMENT_ADDRESS=""):
            r = _client(self.org.owner).post("/api/billing/btc/start/",
                                             {"organization": self.org.id, "plan": "basic"},
                                             format="json")
        self.assertEqual(r.status_code, 404)


@override_settings(**ON)
class ConfirmTest(TestCase):
    def setUp(self):
        self.org = create_workspace(_user("c@btc.example"), "Acme")
        self.admin = _user("admin@btc.example")
        self.plan = _plan()
        self.payment = btcpay.create_request(self.org, self.plan, "weekly",
                                             self.org.owner, Decimal("25"))

    def _confirm(self):
        return btcpay.confirm(self.payment, admin_user=self.admin)

    def test_confirming_activates_the_plan_paid_for(self):
        self.assertTrue(self._confirm())
        sub = Subscription.objects.get(organization=self.org)
        self.assertEqual(sub.status, Subscription.Status.ACTIVE)
        self.assertEqual(sub.plan.slug, "basic")
        self.assertEqual(sub.interval, "weekly")
        self.payment.refresh_from_db()
        self.assertEqual(self.payment.status, "confirmed")
        self.assertEqual(self.payment.reviewed_by, self.admin)

    def test_confirming_twice_activates_once_and_pays_the_referrer_once(self):
        """Idempotency is the money-safety property. A retried admin click, or a
        double submit, must not re-activate or pay a referral twice."""
        with patch("apps.billing.views._award_referral") as award:
            self.assertTrue(self._confirm())
            self.assertFalse(self._confirm())   # second time: no-op
        award.assert_called_once()

    def test_the_referral_payout_is_keyed_on_this_payment(self):
        """Real money changed hands, so a referral fires — tagged with the
        payment id so the webhook/poll/BTC paths can't each pay for it."""
        with patch("apps.billing.views._award_referral") as award:
            self._confirm()
        # paid_ref flows into award via _activate; assert it carries our id.
        _, _, _, ref = award.call_args.args
        self.assertEqual(ref, f"btc:{self.payment.id}")

    def test_rejecting_grants_nothing(self):
        self.assertTrue(btcpay.reject(self.payment, admin_user=self.admin, reason="no coins"))
        sub = Subscription.objects.get(organization=self.org)
        self.assertEqual(sub.status, Subscription.Status.TRIALING)
        self.payment.refresh_from_db()
        self.assertEqual(self.payment.status, "rejected")
        self.assertIn("no coins", self.payment.admin_note)

    def test_a_rejected_payment_cannot_then_be_confirmed(self):
        btcpay.reject(self.payment, admin_user=self.admin)
        self.assertFalse(self._confirm())
        self.assertEqual(Subscription.objects.get(organization=self.org).status,
                         Subscription.Status.TRIALING)


@override_settings(**ON)
class AdminActionTest(TestCase):
    """The admin surface, since that's where confirmation actually happens."""

    def setUp(self):
        from django.contrib.admin.sites import AdminSite
        from apps.billing.admin import BtcPaymentAdmin
        self.org = create_workspace(_user("a@btc.example"), "Acme")
        self.admin_user = _user("staff@btc.example")
        self.admin = BtcPaymentAdmin(BtcPayment, AdminSite())
        self.payment = btcpay.create_request(self.org, _plan(), "weekly",
                                             self.org.owner, Decimal("25"))

    def _req(self):
        from django.test import RequestFactory
        r = RequestFactory().post("/admin/")
        r.user = self.admin_user
        r._messages = _Msgs()
        return r

    def test_confirm_action_activates(self):
        self.admin.confirm_payments(self._req(), BtcPayment.objects.filter(pk=self.payment.pk))
        self.assertEqual(Subscription.objects.get(organization=self.org).status,
                         Subscription.Status.ACTIVE)

    def test_confirm_action_skips_already_decided(self):
        btcpay.confirm(self.payment, admin_user=self.admin_user)
        req = self._req()
        self.admin.confirm_payments(req, BtcPayment.objects.filter(pk=self.payment.pk))
        self.assertIn("skipped", " ".join(req._messages.sent).lower())


class _Msgs:
    def __init__(self): self.sent = []
    def add(self, level, message, extra_tags=""): self.sent.append(str(message))



def _stock(host="stock.cc"):
    """A registered, verified, unsold private domain — what private_stock() sees."""
    return ShortDomain.objects.create(host=host, active=True, is_shared=False,
                                      verified_at=timezone.now())


@override_settings(**ON, PRIVATE_DOMAIN_PRICE=10)
class DomainPaymentTest(TestCase):
    """BTC for a PRIVATE DOMAIN. The money-safety rule is the plan rule applied to
    the domain path: starting hands over nothing, an admin confirm creates and
    fulfils the purchase exactly once, and a rejected or repeated confirm assigns
    no domain."""

    def setUp(self):
        self.org = create_workspace(_user("d@btc.example"), "Acme")
        self.admin = _user("dadmin@btc.example")

    def test_starting_records_intent_and_hands_over_no_domain(self):
        stock = _stock()
        p = btcpay.create_domain_request(self.org, self.org.owner, 10,
                                         requested_domain=stock)
        self.assertEqual(p.status, "pending")
        self.assertEqual(p.kind, BtcPayment.Kind.PRIVATE_DOMAIN)
        self.assertIsNone(p.plan_id)
        # Nothing is created or handed over until an admin confirms.
        self.assertFalse(PrivateDomainPurchase.objects.filter(organization=self.org).exists())
        stock.refresh_from_db()
        self.assertIsNone(stock.organization_id)

    def test_confirming_creates_the_purchase_and_assigns_the_domain(self):
        stock = _stock()
        p = btcpay.create_domain_request(self.org, self.org.owner, 10,
                                         requested_domain=stock)
        self.assertTrue(btcpay.confirm(p, admin_user=self.admin))
        p.refresh_from_db()
        self.assertEqual(p.status, "confirmed")
        self.assertEqual(p.reviewed_by, self.admin)
        # The buyer now owns the domain they picked.
        stock.refresh_from_db()
        self.assertEqual(stock.organization_id, self.org.id)
        self.assertIn(stock, ShortDomain.private_for(self.org.id))
        purchase = PrivateDomainPurchase.objects.get(organization=self.org)
        self.assertEqual(purchase.status, PrivateDomainPurchase.Status.FULFILLED)
        self.assertEqual(purchase.domain_id, stock.id)
        self.assertEqual(purchase.amount, 10)

    def test_confirming_twice_assigns_exactly_one_domain(self):
        """Idempotency is the money-safety property here too: a retried admin
        click must not create a second purchase or hand over a second domain."""
        stock, spare = _stock("one.cc"), _stock("two.cc")
        p = btcpay.create_domain_request(self.org, self.org.owner, 10,
                                         requested_domain=stock)
        self.assertTrue(btcpay.confirm(p, admin_user=self.admin))
        self.assertFalse(btcpay.confirm(p, admin_user=self.admin))  # no-op
        self.assertEqual(PrivateDomainPurchase.objects.filter(organization=self.org).count(), 1)
        self.assertEqual(ShortDomain.private_for(self.org.id).count(), 1)
        spare.refresh_from_db()
        self.assertIsNone(spare.organization_id)  # the spare was never touched

    def test_rejecting_a_domain_payment_hands_over_nothing(self):
        stock = _stock()
        p = btcpay.create_domain_request(self.org, self.org.owner, 10,
                                         requested_domain=stock)
        self.assertTrue(btcpay.reject(p, admin_user=self.admin, reason="no coins"))
        self.assertFalse(PrivateDomainPurchase.objects.filter(organization=self.org).exists())
        stock.refresh_from_db()
        self.assertIsNone(stock.organization_id)
        # And a rejected request can never then be confirmed into a domain.
        self.assertFalse(btcpay.confirm(p, admin_user=self.admin))

    def test_an_ordered_host_with_no_stock_is_paid_and_queued(self):
        """Ordering a name we do not hold is paid up front and left in the
        paid-but-no-stock backlog — never silently substituted for another."""
        p = btcpay.create_domain_request(self.org, self.org.owner, 10,
                                         requested_host="go-acme.com")
        self.assertTrue(btcpay.confirm(p, admin_user=self.admin))
        purchase = PrivateDomainPurchase.objects.get(organization=self.org)
        self.assertEqual(purchase.status, PrivateDomainPurchase.Status.PAID)
        self.assertEqual(purchase.requested_host, "go-acme.com")
        self.assertIsNone(purchase.domain_id)
        self.assertEqual(ShortDomain.private_for(self.org.id).count(), 0)


@override_settings(**ON)
class DomainStartEndpointTest(TestCase):
    """The customer endpoint's gate. The deep validation is shared with the
    wallet endpoint; here we only prove the permission wiring is in place."""

    def setUp(self):
        self.org = create_workspace(_user("owner@dbtc.example"), "Acme")

    def test_an_analyst_cannot_start_a_domain_payment(self):
        analyst = _user("analyst@dbtc.example")
        OrganizationMember.objects.create(organization=self.org, user=analyst, role=Role.ANALYST)
        r = _client(analyst).post("/api/links/private-domain/btc/",
                                  {"organization": self.org.id}, format="json")
        self.assertEqual(r.status_code, 403)

@override_settings(BTC_PAYMENT_ADDRESS=ADDR, BLACKFRIDAY_CODE="BF8899",
                   BLACKFRIDAY_ENDS="2099-12-31", BLACKFRIDAY_MULTIPLIER=2)
class BlackFridayBtcTest(TestCase):
    """A BTC payment started with a valid code keeps the offer, even if an admin
    confirms it after the campaign has ended."""

    def setUp(self):
        self.org = create_workspace(_user("bf@btc.example"), "Acme")
        self.client_ = _client(self.org.owner)

    def _start(self, **extra):
        return self.client_.post("/api/billing/btc/start/", {
            "organization": self.org.id, "plan": "pro", "interval": "monthly", **extra},
            format="json")

    def test_monthly_pro_with_code_doubles_period_even_after_campaign_ends(self):
        r = self._start(promo_code="bf8899")
        self.assertEqual(r.status_code, 201, r.content)
        payment = BtcPayment.objects.get(pk=r.json()["id"])
        self.assertEqual(payment.promo_code, "bf8899")
        with override_settings(BLACKFRIDAY_ENDS="2000-01-01"):     # campaign over
            self.assertTrue(btcpay.confirm(payment))
        sub = Subscription.objects.get(organization=self.org)
        days = (sub.period_end - sub.period_start).days
        self.assertGreaterEqual(days, 59)                          # 2 x 30

    def test_no_code_is_a_single_period(self):
        payment = BtcPayment.objects.get(pk=self._start().json()["id"])
        btcpay.confirm(payment)
        sub = Subscription.objects.get(organization=self.org)
        self.assertLess((sub.period_end - sub.period_start).days, 50)   # 30 + rolled-over trial days

    def test_expired_or_wrong_code_is_rejected_at_start(self):
        self.assertEqual(self._start(promo_code="nope").status_code, 400)
        with override_settings(BLACKFRIDAY_ENDS="2000-01-01"):
            self.assertEqual(self._start(promo_code="BF8899").status_code, 400)


class SubscriptionAdminBillingColumnTest(TestCase):
    """The admin list must show the interval a customer actually bought. It used
    to print Plan.__str__, which always said "$25/wk" — even for monthly buyers."""

    def test_billing_column_shows_the_real_interval_and_price(self):
        from django.contrib import admin
        from apps.billing.admin import SubscriptionAdmin
        org = create_workspace(_user("adm@col.example"), "Acme")
        plan = Plan.objects.get(slug="pro")
        sub = Subscription.objects.get(organization=org)
        sub.plan, sub.status, sub.interval = plan, Subscription.Status.ACTIVE, "monthly"
        sub.save()
        a = SubscriptionAdmin(Subscription, admin.site)
        self.assertEqual(a.plan_name(sub), "Pro")
        self.assertEqual(a.billing(sub), f"Monthly · ${plan.price_monthly}/mo")
        self.assertNotIn("/wk", str(plan))
        sub.interval = "yearly"
        self.assertEqual(a.billing(sub), f"Yearly · ${plan.price_yearly}/yr")
        sub.status = Subscription.Status.TRIALING
        self.assertEqual(a.billing(sub), "Trial")
