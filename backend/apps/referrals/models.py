"""Referral rewards: refer a friend, earn credit when they pay.

The shape of the thing:

  * Every user has a Wallet. It carries their referral code, their credit
    balance, and — importantly — it is the row we lock when money moves.
  * A Referral records that one user signed up through another's code. It is
    one-per-referred-user and permanent: you can be referred once, ever.
  * A CreditEntry is a single movement, positive (earned) or negative (spent).
    The ledger is the record; Wallet.balance_cents is a running total kept in
    the same transaction so a balance check can take a row lock instead of
    summing the ledger under concurrency.

Two things this design is deliberately strict about, because the failure modes
cost real money:

  1. **Earning is idempotent.** A payment can reach us twice — the Bachs webhook
     and our own settle-on-return poll both activate a subscription, by design,
     because either one can be the only one that arrives. `source_ref` is unique,
     so the second attempt to pay out for the same payment hits a database
     constraint rather than crediting twice.
  2. **Spending is atomic.** Redemption locks the wallet row, re-reads the
     balance inside the lock, and refuses if it no longer covers the price. Two
     tabs clicking "redeem" at once cannot both succeed.

Amounts are in CENTS throughout. Plan prices are whole dollars in this codebase,
but a reward is 10% of a payment and part-dollar adjustments are the kind of thing that turns
up later; integer cents avoids ever having a float near money.
"""
import secrets
import string

from django.conf import settings
from django.db import models, transaction

#: Share of every real-money payment a referrer earns, as credit. Applied to
#: what the referred user actually paid (plan payments and wallet top-ups),
#: never to spending credit, so credit cannot mint more credit.
REFERRAL_PERCENT = 10

# No vowels, no 0/O/1/I/L — these get read aloud and typed by hand.
_ALPHABET = "23456789BCDFGHJKMNPQRSTVWXYZ"
CODE_LEN = 8


def _new_code() -> str:
    return "".join(secrets.choice(_ALPHABET) for _ in range(CODE_LEN))


class Wallet(models.Model):
    """One per user: their referral code, their balance, and the lock target."""
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                                related_name="wallet")
    code = models.CharField(max_length=16, unique=True, db_index=True, default=_new_code)
    # Running total of the ledger, maintained in the same transaction as the
    # entries. Never write this without a select_for_update on the row.
    balance_cents = models.IntegerField(default=0)
    # Lifetime earned, for display. Separate from balance so spending credit
    # doesn't make someone's referral record appear to shrink.
    earned_cents = models.IntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.user_id}: {self.code} (${self.balance_cents / 100:.2f})"

    @property
    def balance_usd(self) -> float:
        return self.balance_cents / 100


class Referral(models.Model):
    """`referred` signed up through `referrer`'s code."""
    referrer = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                                 related_name="referrals_made")
    # OneToOne: a person is referred once and only once. Re-signing up under a
    # different code must not create a second earning relationship.
    referred = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                                    related_name="referred_by")
    code = models.CharField(max_length=16)
    # Set the first time this referral pays out, so the UI can show "converted"
    # without scanning the ledger.
    first_reward_at = models.DateTimeField(null=True, blank=True)
    reward_count = models.IntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-created_at",)
        constraints = [
            # Self-referral is the first thing anyone tries. The service layer
            # checks it too; this is the backstop that survives a careless
            # caller or a shell session.
            models.CheckConstraint(
                check=~models.Q(referrer=models.F("referred")),
                name="referral_not_self",
            ),
        ]

    def __str__(self):
        return f"{self.referrer_id} -> {self.referred_id}"


class CreditEntry(models.Model):
    """One movement on a wallet. Positive earns, negative spends."""

    class Kind(models.TextChoices):
        EARNED = "earned", "Earned from a referral"
        REDEEMED = "redeemed", "Redeemed against a plan"
        ADJUSTMENT = "adjustment", "Manual adjustment"
        # The wallet started as referral credit only. It now also holds money
        # the customer put in themselves, which is why the kinds below exist:
        # a balance that mixes "we gave you this" with "you paid us this" has
        # to be able to say which is which, for refunds and for accounting.
        TOPUP = "topup", "Added by the customer"
        SPENT = "spent", "Spent on a domain or add-on"
        REFUND = "refund", "Refunded to the wallet"

    wallet = models.ForeignKey(Wallet, on_delete=models.CASCADE, related_name="entries")
    amount_cents = models.IntegerField(help_text="Positive = earned, negative = spent.")
    kind = models.CharField(max_length=12, choices=Kind.choices)
    referral = models.ForeignKey(Referral, on_delete=models.SET_NULL, null=True, blank=True,
                                 related_name="entries")
    # Idempotency key for earnings: "bachs:<session_id>" or similar. Unique, so
    # the webhook and the settle-on-return poll cannot both pay out for one
    # payment. Null for redemptions and manual adjustments, which have no
    # external event to deduplicate against.
    source_ref = models.CharField(max_length=160, null=True, blank=True, unique=True)
    note = models.CharField(max_length=200, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-created_at",)
        indexes = [models.Index(fields=["wallet", "-created_at"])]

    def __str__(self):
        return f"{self.wallet_id} {self.amount_cents:+d} ({self.kind})"


class WalletTopup(models.Model):
    """Money the customer is putting into their own wallet.

    Held as its own row for the same reason PrivateDomainPurchase is: the
    payment and the crediting are separate events, and the webhook is not
    allowed to be the only path that completes one. The browser also polls on
    return from checkout, because a webhook that never arrives would otherwise
    mean money taken and no balance — which is the worst failure this product
    can have.

    amount_cents is written only once the payment is CONFIRMED, from the amount
    Bachs reports. It is not set at checkout time: this is a "pay what you
    want" product, so what we would record then is a guess.
    """
    class Status(models.TextChoices):
        PENDING = "pending", "Awaiting payment"
        CREDITED = "credited", "Paid and credited"
        FAILED = "failed", "Payment did not complete"

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                             related_name="wallet_topups")
    # Which workspace the customer was in when they topped up. The balance is
    # per USER, not per workspace, but support questions arrive as "my team's
    # wallet", so the context is worth keeping.
    organization = models.ForeignKey("organizations.Organization", on_delete=models.SET_NULL,
                                     null=True, blank=True, related_name="wallet_topups")
    bachs_session_id = models.CharField(max_length=120, blank=True, default="", db_index=True)
    amount_cents = models.IntegerField(default=0, help_text="Confirmed amount; 0 until paid.")
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.PENDING,
                              db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    credited_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ("-created_at",)

    def __str__(self):
        return f"{self.user_id} +${self.amount_cents / 100:.2f} ({self.status})"


def wallet_for(user) -> Wallet:
    """The user's wallet, created on first use.

    Lazy rather than created at signup: most users never look at this, and a
    signal on user creation is one more thing that can fail during registration.
    """
    wallet, _ = Wallet.objects.get_or_create(user=user)
    return wallet


def _unique_wallet(user) -> Wallet:
    """get_or_create, retrying once on a code collision.

    An 8-character code from a 28-symbol alphabet collides at a rate nobody will
    ever observe, but `code` is unique and a collision would otherwise surface
    as a failed signup rather than a retry.
    """
    for _ in range(3):
        try:
            with transaction.atomic():
                return wallet_for(user)
        except Exception:
            continue
    return wallet_for(user)


# --- Partner programme ------------------------------------------------------
#
# Partners are agencies, consultants and creators who introduce TryNoBot to
# advertisers. They reuse the referral machinery for attribution (the same
# wallet code, the same one-referrer-per-person rule), but are paid differently:
# a cash commission recorded here and paid out by hand, not wallet credit.
# Commissions are only ever created from a REAL payment (see
# partners.record_commission) and wait out a hold period before they can be paid.


class Partner(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Awaiting review"
        APPROVED = "approved", "Approved"
        REJECTED = "rejected", "Rejected"
        SUSPENDED = "suspended", "Suspended"

    class Kind(models.TextChoices):
        AGENCY = "agency", "Marketing agency"
        CONSULTANT = "consultant", "Consultant / freelancer"
        CREATOR = "creator", "Creator / educator"
        OTHER = "other", "Other"

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                                related_name="partner")
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.PENDING,
                              db_index=True)
    kind = models.CharField(max_length=12, choices=Kind.choices, default=Kind.OTHER)
    display_name = models.CharField(max_length=120)
    website = models.URLField(blank=True, default="")
    audience = models.TextField(blank=True, default="",
                                help_text="How they plan to introduce TryNoBot, and to whom.")
    # Blank = the site default (settings.PARTNER_COMMISSION_PERCENT).
    commission_percent = models.PositiveSmallIntegerField(
        null=True, blank=True, help_text="Override the default commission for this partner.")
    payout_method = models.CharField(max_length=60, blank=True, default="",
                                     help_text="Cryptocurrency and network key, e.g. usdt_trc20.")
    payout_details = models.TextField(blank=True, default="",
                                      help_text="Wallet address on that network. Visible to staff only.")
    admin_note = models.TextField(blank=True, default="")
    applied_at = models.DateTimeField(auto_now_add=True)
    decided_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ("-applied_at",)

    def __str__(self):
        return f"{self.display_name} ({self.status})"

    @property
    def percent(self) -> int:
        if self.commission_percent is not None:
            return self.commission_percent
        return int(getattr(settings, "PARTNER_COMMISSION_PERCENT", 20))


class PartnerPayout(models.Model):
    """Money actually sent to a partner. Recorded by staff after they pay."""
    partner = models.ForeignKey(Partner, on_delete=models.PROTECT, related_name="payouts")
    amount_cents = models.PositiveIntegerField()
    method = models.CharField(max_length=60, blank=True, default="")
    reference = models.CharField(max_length=160, blank=True, default="",
                                 help_text="Transaction id / receipt reference.")
    note = models.CharField(max_length=200, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-created_at",)

    def __str__(self):
        return f"{self.partner_id}: ${self.amount_cents / 100:.2f}"


class PartnerCommission(models.Model):
    """One commission, earned from one payment by one referred customer."""

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"      # waiting out the hold, or payable
        PAID = "paid", "Paid"
        VOID = "void", "Void"               # refunded / fraudulent / reversed

    partner = models.ForeignKey(Partner, on_delete=models.CASCADE, related_name="commissions")
    referral = models.ForeignKey(Referral, on_delete=models.SET_NULL, null=True, blank=True,
                                 related_name="partner_commissions")
    # Unique: a payment reaches us twice (webhook + settle-on-return), by design.
    source_ref = models.CharField(max_length=160, unique=True)
    payment_cents = models.PositiveIntegerField()
    percent = models.PositiveSmallIntegerField()
    commission_cents = models.PositiveIntegerField()
    status = models.CharField(max_length=8, choices=Status.choices, default=Status.PENDING,
                              db_index=True)
    eligible_at = models.DateTimeField(db_index=True)
    payout = models.ForeignKey(PartnerPayout, on_delete=models.SET_NULL, null=True, blank=True,
                               related_name="commissions")
    note = models.CharField(max_length=200, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-created_at",)

    def __str__(self):
        return f"{self.partner_id} +${self.commission_cents / 100:.2f} ({self.status})"
