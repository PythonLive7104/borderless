from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from apps.organizations.models import OrganizationMember, Role, create_workspace

from . import partners
from .models import Partner, PartnerCommission, Referral, Wallet, wallet_for
from .service import award_for_payment


ETH = "0x" + "ab12" * 10
TRON = "T" + "A" * 33
BTC = "bc1q" + "a" * 38


def user(email):
    return get_user_model().objects.create_user(username=email, email=email, password="x12345678")


def make_partner(email="p@partner.example", status=Partner.Status.APPROVED, **kw):
    u = user(email)
    wallet_for(u)
    return Partner.objects.create(user=u, status=status, display_name="Acme Ads",
                                  kind=Partner.Kind.AGENCY, **kw)


def refer(partner, email="c@customer.example"):
    c = user(email)
    return c, Referral.objects.create(referrer=partner.user, referred=c, code="X")


class EarningTest(TestCase):
    def test_approved_partner_earns_a_commission_not_wallet_credit(self):
        p = make_partner()
        c, _ = refer(p)
        award_for_payment(c, "bachs:s1", amount_cents=6900)
        com = PartnerCommission.objects.get()
        self.assertEqual((com.commission_cents, com.percent), (1380, 20))   # 20% of $69
        self.assertEqual(Wallet.objects.get(user=p.user).balance_cents, 0)  # no double pay

    def test_unapproved_partner_gets_ordinary_wallet_credit(self):
        p = make_partner(status=Partner.Status.PENDING)
        c, _ = refer(p)
        award_for_payment(c, "bachs:s1", amount_cents=6900)
        self.assertEqual(PartnerCommission.objects.count(), 0)
        self.assertEqual(Wallet.objects.get(user=p.user).balance_cents, 690)  # 10%

    def test_the_same_payment_pays_once(self):
        p = make_partner()
        c, _ = refer(p)
        award_for_payment(c, "bachs:s1", amount_cents=6900)
        award_for_payment(c, "bachs:s1", amount_cents=6900)
        self.assertEqual(PartnerCommission.objects.count(), 1)

    def test_per_partner_percent_override(self):
        p = make_partner(commission_percent=30)
        c, _ = refer(p)
        award_for_payment(c, "bachs:s1", amount_cents=10000)
        self.assertEqual(PartnerCommission.objects.get().commission_cents, 3000)

    @override_settings(PARTNER_COMMISSION_MONTHS=12)
    def test_stops_after_the_commission_window(self):
        p = make_partner()
        c, r = refer(p)
        Referral.objects.filter(pk=r.pk).update(created_at=timezone.now() - timedelta(days=400))
        award_for_payment(c, "bachs:s1", amount_cents=6900)
        self.assertEqual(PartnerCommission.objects.count(), 0)

    @override_settings(PARTNER_COMMISSION_MONTHS=0)
    def test_zero_months_means_lifetime(self):
        p = make_partner()
        c, r = refer(p)
        Referral.objects.filter(pk=r.pk).update(created_at=timezone.now() - timedelta(days=2000))
        award_for_payment(c, "bachs:s1", amount_cents=6900)
        self.assertEqual(PartnerCommission.objects.count(), 1)

    def test_no_commission_on_a_customer_in_the_partners_own_workspace(self):
        p = make_partner()
        c, _ = refer(p)
        ws = create_workspace(p.user, "Mine")
        OrganizationMember.objects.create(organization=ws, user=c, role=Role.ADMIN)
        award_for_payment(c, "bachs:s1", amount_cents=6900)
        self.assertEqual(PartnerCommission.objects.count(), 0)

    def test_suspended_partner_stops_earning(self):
        p = make_partner(status=Partner.Status.SUSPENDED)
        c, _ = refer(p)
        award_for_payment(c, "bachs:s1", amount_cents=6900)
        self.assertEqual(PartnerCommission.objects.count(), 0)


@override_settings(PARTNER_HOLD_DAYS=30, PARTNER_MIN_PAYOUT_USD=50)
class PayoutTest(TestCase):
    def setUp(self):
        self.p = make_partner(payout_method="PayPal")
        self.c, _ = refer(self.p)

    def earn(self, ref, cents, age_days):
        award_for_payment(self.c, ref, amount_cents=cents)
        PartnerCommission.objects.filter(source_ref=ref).update(
            eligible_at=timezone.now() - timedelta(days=age_days - 30))

    def test_new_commissions_are_held_not_payable(self):
        award_for_payment(self.c, "r1", amount_cents=100000)
        t = partners.totals(self.p)
        self.assertEqual((t["holding_cents"], t["payable_cents"]), (20000, 0))
        self.assertIsNone(partners.create_payout(self.p))

    def test_payable_after_the_hold(self):
        self.earn("r1", 100000, age_days=31)
        t = partners.totals(self.p)
        self.assertEqual((t["holding_cents"], t["payable_cents"]), (0, 20000))

    def test_below_the_minimum_is_not_paid_out(self):
        self.earn("r1", 10000, age_days=31)            # $20 < $50
        self.assertIsNone(partners.create_payout(self.p))

    def test_payout_marks_commissions_paid_once(self):
        self.earn("r1", 20000, age_days=31)            # $40
        self.earn("r2", 10000, age_days=31)            # $20 -> $60 payable
        payout = partners.create_payout(self.p)
        self.assertEqual(payout.amount_cents, 6000)
        self.assertEqual(partners.totals(self.p)["paid_cents"], 6000)
        self.assertIsNone(partners.create_payout(self.p))     # nothing left

    def test_voided_commissions_are_not_paid(self):
        self.earn("r1", 100000, age_days=31)
        PartnerCommission.objects.update(status=PartnerCommission.Status.VOID)
        self.assertEqual(partners.totals(self.p)["earned_cents"], 0)
        self.assertIsNone(partners.create_payout(self.p))


class ApiTest(TestCase):
    def setUp(self):
        self.u = user("apply@partner.example")
        self.c = APIClient(); self.c.force_authenticate(self.u)
        self.good = {"display_name": "Acme", "kind": "agency", "website": "acme.example",
                     "audience": "We run paid media for 20 ecommerce clients."}

    def test_terms_are_public(self):
        r = APIClient().get("/api/referrals/partner/terms/")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(set(r.json()), {"percent", "months", "hold_days", "min_payout_usd", "payout_methods"})

    def test_status_none_before_applying(self):
        self.assertEqual(self.c.get("/api/referrals/partner/").json()["status"], "none")

    def test_apply_creates_a_pending_application(self):
        r = self.c.post("/api/referrals/partner/apply/", self.good, format="json")
        self.assertEqual(r.status_code, 201)
        self.assertEqual(r.json()["status"], "pending")
        self.assertNotIn("totals", r.json())                  # no earnings until approved
        self.assertTrue(Partner.objects.get().website.startswith("https://"))

    def test_apply_needs_a_real_description(self):
        r = self.c.post("/api/referrals/partner/apply/", {**self.good, "audience": "hi"}, format="json")
        self.assertEqual(r.status_code, 400)

    def test_approved_partner_sees_code_and_totals(self):
        self.c.post("/api/referrals/partner/apply/", self.good, format="json")
        Partner.objects.update(status=Partner.Status.APPROVED)
        d = self.c.get("/api/referrals/partner/").json()
        self.assertEqual(d["status"], "approved")
        self.assertTrue(d["code"])
        self.assertEqual(d["totals"]["earned_cents"], 0)

    def test_approved_partner_cannot_overwrite_their_standing_by_reapplying(self):
        self.c.post("/api/referrals/partner/apply/", self.good, format="json")
        Partner.objects.update(status=Partner.Status.APPROVED)
        r = self.c.post("/api/referrals/partner/apply/", self.good, format="json")
        self.assertEqual(r.status_code, 400)

    def test_rejected_applicant_can_reapply(self):
        self.c.post("/api/referrals/partner/apply/", self.good, format="json")
        Partner.objects.update(status=Partner.Status.REJECTED)
        r = self.c.post("/api/referrals/partner/apply/", self.good, format="json")
        self.assertEqual(r.status_code, 201)
        self.assertEqual(Partner.objects.get().status, "pending")

    def test_only_approved_partners_edit_payout_details(self):
        self.c.post("/api/referrals/partner/apply/", self.good, format="json")
        r = self.c.patch("/api/referrals/partner/payout-details/", {"payout_method": "btc"}, format="json")
        self.assertEqual(r.status_code, 403)
        Partner.objects.update(status=Partner.Status.APPROVED)
        r = self.c.patch("/api/referrals/partner/payout-details/",
                         {"payout_method": "eth", "payout_details": ETH}, format="json")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(Partner.objects.get().payout_details, ETH)

    def test_requires_login(self):
        self.assertEqual(APIClient().get("/api/referrals/partner/").status_code, 401)

    def test_a_partners_referrals_are_masked(self):
        self.c.post("/api/referrals/partner/apply/", self.good, format="json")
        Partner.objects.update(status=Partner.Status.APPROVED)
        p = Partner.objects.get()
        refer(p, "customer.name@client.example")
        rows = self.c.get("/api/referrals/partner/").json()["referrals"]
        self.assertNotIn("customer.name", rows[0]["masked_email"])


class PayoutMethodTest(TestCase):
    def test_exactly_five_cryptocurrency_options_each_naming_its_network(self):
        opts = partners.payout_method_options()
        self.assertEqual(len(opts), 5)
        self.assertIn("TRC-20", " ".join(o["label"] for o in opts))
        self.assertEqual(APIClient().get("/api/referrals/partner/terms/").json()["payout_methods"], opts)

    def test_valid_addresses_are_accepted(self):
        self.assertEqual(partners.clean_payout("eth", ETH), ("eth", ETH))
        self.assertEqual(partners.clean_payout("usdt_trc20", TRON)[0], "usdt_trc20")
        self.assertEqual(partners.clean_payout("btc", BTC)[0], "btc")

    def test_blank_is_allowed_so_it_can_be_set_later(self):
        self.assertEqual(partners.clean_payout("", ""), ("", ""))

    def test_an_address_for_the_wrong_network_is_refused(self):
        with self.assertRaises(ValueError):
            partners.clean_payout("usdt_trc20", ETH)         # an Ethereum address on Tron
        with self.assertRaises(ValueError):
            partners.clean_payout("eth", TRON)

    def test_method_without_address_and_unknown_method_are_refused(self):
        with self.assertRaises(ValueError):
            partners.clean_payout("btc", "")
        with self.assertRaises(ValueError):
            partners.clean_payout("PayPal", "a@b.example")

    def test_apply_rejects_a_bad_address(self):
        u = user("x@y.example"); c = APIClient(); c.force_authenticate(u)
        r = c.post("/api/referrals/partner/apply/", {
            "display_name": "A", "kind": "agency", "audience": "We advise ecommerce brands on ads.",
            "payout_method": "btc", "payout_details": "not-an-address"}, format="json")
        self.assertEqual(r.status_code, 400)
        self.assertIn("valid", r.json()["detail"])


@override_settings(PARTNER_NOTIFY_EMAIL="ops@trynobot.test", DEFAULT_FROM_EMAIL="noreply@trynobot.test")
class NotificationTest(TestCase):
    def setUp(self):
        from django.core import mail
        self.mail = mail
        self.u = user("applicant@partner.example")
        self.c = APIClient(); self.c.force_authenticate(self.u)
        self.good = {"display_name": "Acme", "kind": "agency",
                     "audience": "We run paid media for 20 ecommerce clients."}

    def test_an_application_emails_the_operator(self):
        self.c.post("/api/referrals/partner/apply/", self.good, format="json")
        self.assertEqual(len(self.mail.outbox), 1)
        m = self.mail.outbox[0]
        self.assertEqual(m.to, ["ops@trynobot.test"])
        self.assertIn("Acme", m.subject)
        self.assertIn("applicant@partner.example", m.body)

    def test_a_rejected_application_that_is_resubmitted_alerts_again(self):
        self.c.post("/api/referrals/partner/apply/", self.good, format="json")
        Partner.objects.update(status=Partner.Status.REJECTED)
        self.c.post("/api/referrals/partner/apply/", self.good, format="json")
        self.assertEqual(len(self.mail.outbox), 2)

    def test_an_invalid_application_sends_nothing(self):
        self.c.post("/api/referrals/partner/apply/", {**self.good, "audience": "x"}, format="json")
        self.assertEqual(len(self.mail.outbox), 0)

    @override_settings(PARTNER_NOTIFY_EMAIL="", ABUSE_NOTIFY_EMAIL="", ABUSE_EMAIL="")
    def test_no_inbox_configured_still_accepts_the_application(self):
        r = self.c.post("/api/referrals/partner/apply/", self.good, format="json")
        self.assertEqual(r.status_code, 201)
        self.assertEqual(len(self.mail.outbox), 0)

    def test_approval_and_rejection_email_the_applicant(self):
        p = make_partner("decide@partner.example", status=Partner.Status.PENDING)
        partners.notify_decision(Partner.objects.get(pk=p.pk))        # pending: nothing
        self.assertEqual(len(self.mail.outbox), 0)
        p.status = Partner.Status.APPROVED; partners.notify_decision(p)
        p.status = Partner.Status.REJECTED; partners.notify_decision(p)
        self.assertEqual([m.to for m in self.mail.outbox], [["decide@partner.example"]] * 2)
        self.assertIn("approved", self.mail.outbox[0].subject)
