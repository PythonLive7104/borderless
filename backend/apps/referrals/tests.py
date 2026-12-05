from unittest.mock import patch
from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.test import TestCase

from apps.billing.models import Plan
from apps.referrals.models import REFERRAL_PERCENT, CreditEntry, Referral, Wallet, wallet_for
from apps.referrals.service import (RedeemError, attach_referral, award_for_payment,
                                    can_cover, redeem, summary)

User = get_user_model()


def make_user(email):
    return User.objects.create_user(username=email, email=email, password="testpass123")


class AttachReferralTest(TestCase):
    def setUp(self):
        self.alice = make_user("alice@example.com")
        self.bob = make_user("bob@example.com")
        self.code = wallet_for(self.alice).code

    def test_attaches_a_valid_code(self):
        r = attach_referral(self.bob, self.code)
        self.assertIsNotNone(r)
        self.assertEqual(r.referrer, self.alice)

    def test_code_is_case_insensitive_and_trimmed(self):
        self.assertIsNotNone(attach_referral(self.bob, f"  {self.code.lower()} "))

    def test_unknown_code_is_ignored_not_an_error(self):
        """A stale or mistyped referral link must never block a signup."""
        self.assertIsNone(attach_referral(self.bob, "NOTACODE"))
        self.assertIsNone(attach_referral(self.bob, ""))

    def test_cannot_refer_yourself(self):
        self.assertIsNone(attach_referral(self.alice, self.code))

    def test_self_referral_is_refused_by_the_database_too(self):
        """The service checks it; this proves the constraint behind it."""
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Referral.objects.create(referrer=self.alice, referred=self.alice, code=self.code)

    def test_a_person_can_only_be_referred_once(self):
        carol = make_user("carol@example.com")
        attach_referral(self.bob, self.code)
        self.assertIsNone(attach_referral(self.bob, wallet_for(carol).code))
        self.assertEqual(Referral.objects.filter(referred=self.bob).count(), 1)


PAID = 2000                       # a $20 payment by the referred user
REWARD_CENTS = PAID * REFERRAL_PERCENT // 100   # 10% of it: $2.00


class AwardTest(TestCase):
    def setUp(self):
        self.alice = make_user("alice@example.com")
        self.bob = make_user("bob@example.com")
        attach_referral(self.bob, wallet_for(self.alice).code)

    def test_payment_credits_the_referrer(self):
        entry = award_for_payment(self.bob, "bachs:sess_1", amount_cents=PAID)
        self.assertIsNotNone(entry)
        w = wallet_for(self.alice)
        self.assertEqual(w.balance_cents, REWARD_CENTS)
        self.assertEqual(w.earned_cents, REWARD_CENTS)

    def test_reward_is_ten_percent_of_what_was_paid(self):
        self.assertEqual(REFERRAL_PERCENT, 10)
        award_for_payment(self.bob, "bachs:big", amount_cents=69_00)   # Basic monthly
        self.assertEqual(wallet_for(self.alice).balance_cents, 690)

    def test_reward_rounds_down_and_zero_pays_nothing(self):
        self.assertIsNotNone(award_for_payment(self.bob, "bachs:odd", amount_cents=1999))
        self.assertEqual(wallet_for(self.alice).balance_cents, 199)
        self.assertIsNone(award_for_payment(self.bob, "bachs:none", amount_cents=0))
        self.assertIsNone(award_for_payment(self.bob, "bachs:free"))

    def test_a_confirmed_topup_pays_the_referrer(self):
        from apps.referrals.models import WalletTopup
        from apps.referrals.service import complete_topup
        topup = WalletTopup.objects.create(user=self.bob, bachs_session_id="sess_t1")
        with patch("apps.billing.bachs.amount_cents", return_value=5000):
            complete_topup(topup, {})
        self.assertEqual(wallet_for(self.bob).balance_cents, 5000)
        self.assertEqual(wallet_for(self.alice).balance_cents, 500)

    def test_every_payment_earns_again(self):
        award_for_payment(self.bob, "bachs:sess_1", amount_cents=PAID)
        award_for_payment(self.bob, "bachs:sess_2", amount_cents=PAID)
        self.assertEqual(wallet_for(self.alice).balance_cents, 2 * REWARD_CENTS)
        self.assertEqual(Referral.objects.get(referred=self.bob).reward_count, 2)

    def test_the_same_payment_never_pays_twice(self):
        """The webhook and the settle-on-return poll both activate a paid
        subscription by design. Exactly one of them may pay out."""
        self.assertIsNotNone(award_for_payment(self.bob, "bachs:sess_1", amount_cents=PAID))
        self.assertIsNone(award_for_payment(self.bob, "bachs:sess_1", amount_cents=PAID))
        self.assertEqual(wallet_for(self.alice).balance_cents, REWARD_CENTS)

    def test_a_payment_by_an_unreferred_user_pays_nobody(self):
        dave = make_user("dave@example.com")
        self.assertIsNone(award_for_payment(dave, "bachs:sess_9", amount_cents=PAID))
        self.assertEqual(CreditEntry.objects.count(), 0)

    def test_first_reward_at_is_set_once(self):
        award_for_payment(self.bob, "bachs:sess_1", amount_cents=PAID)
        first = Referral.objects.get(referred=self.bob).first_reward_at
        award_for_payment(self.bob, "bachs:sess_2", amount_cents=PAID)
        self.assertEqual(Referral.objects.get(referred=self.bob).first_reward_at, first)


class RedeemTest(TestCase):
    def setUp(self):
        self.alice = make_user("alice@example.com")
        self.plan = Plan.objects.get(slug="basic")   # $25 weekly, $69 monthly

    def _give(self, cents):
        w = wallet_for(self.alice)
        CreditEntry.objects.create(wallet=w, amount_cents=cents,
                                   kind=CreditEntry.Kind.ADJUSTMENT)
        w.balance_cents += cents
        w.save(update_fields=["balance_cents"])

    def test_cannot_redeem_without_enough_credit(self):
        self._give(2400)  # $24 against a $25 weekly plan
        self.assertFalse(can_cover(self.alice, self.plan, "weekly"))
        with self.assertRaises(RedeemError):
            redeem(self.alice, self.plan, "weekly", organization_id=1)

    def test_redeeming_spends_exactly_the_price(self):
        self._give(3000)  # $30
        redeem(self.alice, self.plan, "weekly", organization_id=1)
        self.assertEqual(wallet_for(self.alice).balance_cents, 3000 - 2500)

    def test_redeeming_does_not_reduce_lifetime_earned(self):
        """Spending credit must not make someone's referral record shrink."""
        bob = make_user("bob@example.com")
        attach_referral(bob, wallet_for(self.alice).code)
        for i in range(13):  # 13 x $2 = $26, enough for a $25 week
            award_for_payment(bob, f"bachs:s{i}", amount_cents=PAID)
        earned_before = wallet_for(self.alice).earned_cents
        redeem(self.alice, self.plan, "weekly", organization_id=1)
        w = wallet_for(self.alice)
        self.assertEqual(w.earned_cents, earned_before)
        self.assertEqual(w.balance_cents, 2600 - 2500)

    def test_balance_always_equals_the_ledger(self):
        """The running total is a convenience; the entries are the record. If
        they ever disagree, the balance is wrong and someone is owed money."""
        bob = make_user("bob@example.com")
        attach_referral(bob, wallet_for(self.alice).code)
        for i in range(13):
            award_for_payment(bob, f"bachs:s{i}", amount_cents=PAID)
        redeem(self.alice, self.plan, "weekly", organization_id=1)
        w = wallet_for(self.alice)
        ledger = sum(e.amount_cents for e in CreditEntry.objects.filter(wallet=w))
        self.assertEqual(w.balance_cents, ledger)

    def test_yearly_costs_more_credit_than_weekly(self):
        self._give(100_000)
        redeem(self.alice, self.plan, "yearly", organization_id=1)
        self.assertEqual(wallet_for(self.alice).balance_cents,
                         100_000 - self.plan.price_yearly * 100)


class SummaryTest(TestCase):
    def test_masks_the_referred_email(self):
        """The referrer is owed credit, not the personal details of someone who
        clicked their link."""
        alice = make_user("alice@example.com")
        bob = make_user("bobbytables@example.com")
        attach_referral(bob, wallet_for(alice).code)
        data = summary(alice)
        shown = data["referrals"][0]["masked_email"]
        self.assertNotIn("bobbytables", shown)
        self.assertIn("@example.com", shown)
        self.assertEqual(data["referred_count"], 1)
        self.assertEqual(data["paying_count"], 0)

    def test_paying_count_follows_payment(self):
        alice = make_user("alice@example.com")
        bob = make_user("bob@example.com")
        attach_referral(bob, wallet_for(alice).code)
        award_for_payment(bob, "bachs:s1", amount_cents=PAID)
        self.assertEqual(summary(alice)["paying_count"], 1)


class WalletTest(TestCase):
    def test_wallet_is_created_once_per_user(self):
        alice = make_user("alice@example.com")
        self.assertEqual(wallet_for(alice).pk, wallet_for(alice).pk)
        self.assertEqual(Wallet.objects.filter(user=alice).count(), 1)

    def test_codes_are_unique(self):
        codes = {wallet_for(make_user(f"u{i}@example.com")).code for i in range(25)}
        self.assertEqual(len(codes), 25)


class MoneyPrimitivesTest(TestCase):
    """credit / debit / refund. The locking discipline lives here, so the
    guarantees are pinned here rather than inferred from the call sites."""

    def setUp(self):
        from apps.referrals.service import credit
        self.u = make_user("money@example.com")
        self.credit = credit

    def test_credit_adds_to_the_balance(self):
        self.credit(self.u, 2500, kind=CreditEntry.Kind.TOPUP)
        self.assertEqual(wallet_for(self.u).balance_cents, 2500)

    def test_credit_is_idempotent_on_source_ref(self):
        """The webhook and the settle-on-return poll both fire, by design."""
        ref = "bachs:topup:sess_1"
        first = self.credit(self.u, 2500, kind=CreditEntry.Kind.TOPUP, source_ref=ref)
        second = self.credit(self.u, 2500, kind=CreditEntry.Kind.TOPUP, source_ref=ref)
        self.assertIsNotNone(first)
        self.assertIsNone(second)
        self.assertEqual(wallet_for(self.u).balance_cents, 2500)

    def test_credit_without_a_ref_is_not_deduplicated(self):
        """Two genuine manual adjustments must both land."""
        self.credit(self.u, 100, kind=CreditEntry.Kind.ADJUSTMENT)
        self.credit(self.u, 100, kind=CreditEntry.Kind.ADJUSTMENT)
        self.assertEqual(wallet_for(self.u).balance_cents, 200)

    def test_debit_takes_the_money(self):
        from apps.referrals.service import debit
        self.credit(self.u, 5000, kind=CreditEntry.Kind.TOPUP)
        debit(self.u, 2500, kind=CreditEntry.Kind.SPENT, note="domain")
        self.assertEqual(wallet_for(self.u).balance_cents, 2500)

    def test_debit_refuses_to_overdraw(self):
        from apps.referrals.service import debit
        self.credit(self.u, 1000, kind=CreditEntry.Kind.TOPUP)
        with self.assertRaises(RedeemError):
            debit(self.u, 2500, kind=CreditEntry.Kind.SPENT)
        self.assertEqual(wallet_for(self.u).balance_cents, 1000)

    def test_a_refused_debit_writes_no_ledger_entry(self):
        """A balance that disagrees with its ledger is unauditable."""
        from apps.referrals.service import debit
        self.credit(self.u, 1000, kind=CreditEntry.Kind.TOPUP)
        before = CreditEntry.objects.count()
        with self.assertRaises(RedeemError):
            debit(self.u, 2500, kind=CreditEntry.Kind.SPENT)
        self.assertEqual(CreditEntry.objects.count(), before)

    def test_the_ledger_always_sums_to_the_balance(self):
        from django.db.models import Sum
        from apps.referrals.service import debit, refund
        self.credit(self.u, 5000, kind=CreditEntry.Kind.TOPUP)
        debit(self.u, 1500, kind=CreditEntry.Kind.SPENT)
        refund(self.u, 1500, note="could not source it")
        debit(self.u, 2000, kind=CreditEntry.Kind.SPENT)
        w = wallet_for(self.u)
        total = CreditEntry.objects.filter(wallet=w).aggregate(s=Sum("amount_cents"))["s"]
        self.assertEqual(total, w.balance_cents)
        self.assertEqual(w.balance_cents, 3000)

    def test_zero_and_negative_amounts_are_rejected(self):
        from apps.referrals.service import debit
        for bad in (0, -100):
            with self.assertRaises(ValueError):
                self.credit(self.u, bad, kind=CreditEntry.Kind.TOPUP)
            with self.assertRaises(ValueError):
                debit(self.u, bad, kind=CreditEntry.Kind.SPENT)


class AmountExtractionTest(TestCase):
    """Reading the paid amount out of whatever shape Bachs sends.

    This is the one place in the wallet where a wrong answer silently loses or
    invents money, so the accepted shapes are pinned and the unreadable case is
    required to return None rather than a guess.
    """

    def test_reads_minor_units_exactly(self):
        from apps.billing.bachs import amount_cents
        self.assertEqual(amount_cents({"amount_cents": 2500}), 2500)
        self.assertEqual(amount_cents({"data": {"amount_total": 1999}}), 1999)

    def test_reads_major_units_as_number_or_string(self):
        from apps.billing.bachs import amount_cents
        self.assertEqual(amount_cents({"amount": 20}), 2000)
        self.assertEqual(amount_cents({"amount": 20.5}), 2050)
        self.assertEqual(amount_cents({"total": "20.00"}), 2000)
        self.assertEqual(amount_cents({"amount": "$1,250.50"}), 125050)
        self.assertEqual(amount_cents({"amount": {"amount": "35.00"}}), 3500)

    def test_unreadable_returns_none_rather_than_guessing(self):
        from apps.billing.bachs import amount_cents
        for payload in ({}, None, "nope", {"status": "paid"},
                        {"amount": 0}, {"amount": "free"}, {"amount": -5}):
            self.assertIsNone(amount_cents(payload), payload)


class CompleteTopupTest(TestCase):
    def setUp(self):
        from apps.referrals.models import WalletTopup
        self.u = make_user("topup@example.com")
        self.topup = WalletTopup.objects.create(user=self.u, bachs_session_id="sess_9")
        self.WalletTopup = WalletTopup

    def test_credits_the_amount_bachs_reports(self):
        from apps.referrals.service import complete_topup
        complete_topup(self.topup, {"amount": "40.00"})
        self.topup.refresh_from_db()
        self.assertEqual(self.topup.status, self.WalletTopup.Status.CREDITED)
        self.assertEqual(self.topup.amount_cents, 4000)
        self.assertEqual(wallet_for(self.u).balance_cents, 4000)

    def test_an_unreadable_amount_credits_nothing(self):
        """Money taken with no balance added must fail loudly, not quietly —
        and must never be papered over with an assumed figure."""
        from apps.referrals.service import complete_topup
        self.assertIsNone(complete_topup(self.topup, {"status": "paid"}))
        self.topup.refresh_from_db()
        self.assertEqual(self.topup.status, self.WalletTopup.Status.PENDING)
        self.assertEqual(wallet_for(self.u).balance_cents, 0)

    def test_the_webhook_and_the_poll_cannot_both_credit(self):
        from apps.referrals.service import complete_topup
        payload = {"amount": "40.00"}
        complete_topup(self.topup, payload)
        self.topup.refresh_from_db()
        self.assertIsNone(complete_topup(self.topup, payload))
        self.assertEqual(wallet_for(self.u).balance_cents, 4000)


class TopupProductChoiceTest(TestCase):
    """Fixed-amount top-ups: the button picks a Bachs product; only Bachs'
    confirmed payment ever moves a balance."""

    def setUp(self):
        from rest_framework.test import APIClient
        self.u = make_user("pick@example.com")
        self.c = APIClient()
        self.c.force_authenticate(user=self.u)

    def _post(self, body, products, single=""):
        from django.test import override_settings
        with override_settings(BACHS_WALLET_TOPUP_PRODUCTS=products,
                               BACHS_PRODUCT_WALLET_TOPUP=single), \
             patch("apps.billing.bachs.is_enabled", return_value=True), \
             patch("apps.billing.bachs.create_checkout_session",
                   return_value=({"checkout_url": "https://pay.example/x", "id": "sess_1"}, None)) as m:
            r = self.c.post("/api/referrals/topup/", body, format="json")
        return r, m

    def test_the_chosen_amount_selects_its_product(self):
        r, m = self._post({"amount": 25}, {10: "prod_10", 25: "prod_25"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(m.call_args.kwargs["product_id"], "prod_25")

    def test_an_amount_we_do_not_sell_is_refused(self):
        r, m = self._post({"amount": 999}, {10: "prod_10"})
        self.assertEqual(r.status_code, 400)
        m.assert_not_called()

    def test_amount_is_required_when_amounts_are_configured(self):
        r, m = self._post({}, {10: "prod_10"}, single="prod_any")
        self.assertEqual(r.status_code, 400)
        m.assert_not_called()

    def test_single_product_still_works_without_an_amount(self):
        r, m = self._post({}, {}, single="prod_single")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(m.call_args.kwargs["product_id"], "prod_single")

    def test_options_endpoint_lists_amounts_sorted(self):
        from django.test import override_settings
        with override_settings(BACHS_WALLET_TOPUP_PRODUCTS={50: "c", 10: "a", 25: "b"},
                               BACHS_PRODUCT_WALLET_TOPUP=""):
            r = self.c.get("/api/referrals/topup/options/")
        self.assertEqual(r.data, {"amounts": [10, 25, 50], "available": True})

    def test_nothing_configured_means_unavailable(self):
        from django.test import override_settings
        with override_settings(BACHS_WALLET_TOPUP_PRODUCTS={}, BACHS_PRODUCT_WALLET_TOPUP=""):
            r = self.c.get("/api/referrals/topup/options/")
        self.assertEqual(r.data, {"amounts": [], "available": False})

    def test_settings_parser_ignores_malformed_entries(self):
        from config.settings import _topup_amounts
        self.assertEqual(_topup_amounts("10=a, 25 = b ,x=c,0=d,30=,=e"), {10: "a", 25: "b"})
