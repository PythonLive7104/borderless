import math
from datetime import timedelta
from django.conf import settings
from django.db import models
from django.utils import timezone
from apps.organizations.models import Organization

TRIAL_DAYS = 7

# Billing intervals. All three are prepaid access windows, not recurring
# charges: access simply expires at period_end and has to be bought again.
WEEKLY, MONTHLY, YEARLY = "weekly", "monthly", "yearly"
PERIOD_DAYS = 7           # weekly billing — kept as the module-level default
MONTHLY_PERIOD_DAYS = 30
YEARLY_PERIOD_DAYS = 365
INTERVAL_DAYS = {WEEKLY: PERIOD_DAYS, MONTHLY: MONTHLY_PERIOD_DAYS,
                 YEARLY: YEARLY_PERIOD_DAYS}

# How many months of allowance one period of each interval buys. Caps are
# stored per month (see monthly_ad_clicks), so this is the multiplier that
# converts them. Weekly is a quarter of a month by the same four-weeks-to-a-
# month convention the pricing toggle uses.
INTERVAL_MONTHS = {WEEKLY: 0.25, MONTHLY: 1, YEARLY: 12}


class Interval(models.TextChoices):
    WEEKLY = WEEKLY, "Weekly"
    MONTHLY = MONTHLY, "Monthly"
    YEARLY = YEARLY, "Yearly"


class Plan(models.Model):
    slug = models.SlugField(unique=True)
    name = models.CharField(max_length=60)
    price = models.IntegerField(help_text="USD per week")
    price_monthly = models.IntegerField(default=0, help_text="USD per month (0 = monthly not offered)")
    price_yearly = models.IntegerField(default=0, help_text="USD per year (0 = yearly not offered)")
    monthly_events = models.BigIntegerField(help_text="Metered event limit per period")
    # The meter customers are sold on and compare against rivals, who all
    # price in "ad clicks protected". Events stay as the technical backstop:
    # a site with no paid traffic has an ad-click count of zero forever, so
    # ad clicks alone cannot bound usage.
    monthly_ad_clicks = models.BigIntegerField(
        default=0, help_text="Paid ad clicks included per MONTH (0 = unlimited)")
    # Inbound notification quota (the ntfy-style feed). Paid plans get this many
    # notifications PER DAY; free/trial workspaces get billing.FREE_NOTIFY_DAILY
    # per day instead.
    notify_daily_limit = models.BigIntegerField(
        default=0, help_text="Inbound notifications per DAY on this plan (0 = unlimited)")
    retention_days = models.IntegerField(default=30)
    team_members = models.IntegerField(default=3, help_text="0 = unlimited")
    max_websites = models.IntegerField(default=0, help_text="Domains cap on WEEKLY billing (0 = unlimited)")
    max_websites_monthly = models.IntegerField(default=0, help_text="Domains cap on MONTHLY billing (0 = same as weekly)")
    max_websites_yearly = models.IntegerField(default=0, help_text="Domains cap on YEARLY billing (0 = same as monthly)")
    max_campaigns = models.IntegerField(default=0, help_text="0 = unlimited")
    max_redirects = models.IntegerField(default=0, help_text="Redirect cap on WEEKLY billing (0 = unlimited)")
    max_redirects_monthly = models.IntegerField(default=0, help_text="Redirect cap on MONTHLY billing (0 = same as weekly)")
    max_redirects_yearly = models.IntegerField(default=0, help_text="Redirect cap on YEARLY billing (0 = same as monthly)")
    sort = models.IntegerField(default=0)
    # Maps this plan to a product created in the Bachs dashboard. Checkout uses
    # it. Each interval is a separate Bachs product with its own price.
    bachs_product_id = models.CharField(max_length=80, blank=True, default="",
                                        help_text="Bachs product for the WEEKLY price.")
    bachs_product_id_monthly = models.CharField(max_length=80, blank=True, default="",
                                                help_text="Bachs product for the MONTHLY price.")
    bachs_product_id_yearly = models.CharField(max_length=80, blank=True, default="",
                                               help_text="Bachs product for the YEARLY price.")

    class Meta:
        ordering = ["sort"]

    def __str__(self):
        return f"{self.name} (${self.price}/wk)"

    def _cap_for(self, interval: str, weekly: int, monthly: int, yearly: int) -> int:
        """Resolve a per-interval cap, falling back down the ladder.

        A longer window buys a bigger allowance, not just more time, so caps
        are per-interval like the price. 0 means "same as the interval below",
        so a tier that doesn't differentiate needs no extra value — and a
        yearly cap left unset inherits the monthly one rather than silently
        dropping to the weekly figure.
        """
        if interval == YEARLY:
            return yearly or monthly or weekly
        if interval == MONTHLY:
            return monthly or weekly
        return weekly

    def redirects_for(self, interval: str) -> int:
        return self._cap_for(interval, self.max_redirects,
                             self.max_redirects_monthly, self.max_redirects_yearly)

    def websites_for(self, interval: str) -> int:
        return self._cap_for(interval, self.max_websites,
                             self.max_websites_monthly, self.max_websites_yearly)

    def ad_clicks_for(self, interval: str) -> int:
        """Included ad clicks for one period of `interval`.

        The cap is stored monthly and scaled by INTERVAL_MONTHS. 0 stays 0 —
        unlimited is unlimited on every interval. Rounded up, never down: a
        rounding error should never shrink what somebody paid for.
        """
        if not self.monthly_ad_clicks:
            return 0
        months = INTERVAL_MONTHS.get(interval, INTERVAL_MONTHS[WEEKLY])
        return math.ceil(self.monthly_ad_clicks * months)

    def price_for(self, interval: str) -> int:
        if interval == YEARLY:
            return self.price_yearly
        if interval == MONTHLY:
            return self.price_monthly
        return self.price

    def product_for(self, interval: str) -> str:
        """Bachs product id for this tier + interval, DB field first then env.

        No fallback between intervals on purpose: billing an annual signup
        against the monthly product would charge the wrong amount, which is a
        worse failure than refusing the checkout.
        """
        from django.conf import settings
        if interval == YEARLY:
            return (self.bachs_product_id_yearly
                    or settings.BACHS_PRODUCTS_YEARLY.get(self.slug, ""))
        if interval == MONTHLY:
            return (self.bachs_product_id_monthly
                    or settings.BACHS_PRODUCTS_MONTHLY.get(self.slug, ""))
        return self.bachs_product_id or settings.BACHS_PRODUCTS.get(self.slug, "")

    def offers(self, interval: str) -> bool:
        """Whether this tier can currently be bought on that interval."""
        return self.price_for(interval) > 0


class Subscription(models.Model):
    class Status(models.TextChoices):
        TRIALING = "trialing", "Trialing"
        ACTIVE = "active", "Active"
        CANCELED = "canceled", "Canceled"

    organization = models.OneToOneField(Organization, on_delete=models.CASCADE, related_name="subscription")
    plan = models.ForeignKey(Plan, on_delete=models.PROTECT, related_name="subscriptions")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.TRIALING)
    period_start = models.DateTimeField(default=timezone.now)
    # Explicit end of the current paid period. Weekly access expires here and must
    # be renewed; rollover (start_period) can push it past a bare 7 days.
    period_end = models.DateTimeField(null=True, blank=True)
    trial_end = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    # Opt-in, off by default. When on, the workspace owner's WALLET (never a
    # card) pays for the next period shortly before access runs out, if the
    # balance covers it in full. Left off, nothing ever renews by itself.
    auto_renew = models.BooleanField(default=False)
    # Access that was GIVEN, not bought: granted by staff (grant_plan, the staff
    # change-plan route) rather than paid for. Nothing else distinguishes a comp
    # from a purchase, because a card payment leaves no durable row of its own.
    # Excluded from every customer count we publish. Cleared automatically the
    # moment real money arrives (see views._activate), so a comped workspace that
    # later pays becomes an ordinary customer.
    comped = models.BooleanField(default=False, db_index=True)
    # The access deadline we last emailed an "expired" notice for. Keyed on the
    # deadline rather than a flag so renewing and later lapsing again sends a
    # fresh notice, while the hourly job can never send the same one twice.
    expiry_notice_for = models.DateTimeField(null=True, blank=True)
    # Set when this workspace is covered by its owner's Agency subscription held
    # on ANOTHER workspace (see billing/agency.py). The row mirrors the parent's
    # plan and dates so every existing access and limit check works unchanged.
    # Never counted as a customer: nobody paid for it separately.
    covered_by = models.ForeignKey("self", null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name="covers")

    # Bachs checkout session id for the most recent upgrade attempt.
    bachs_session_id = models.CharField(max_length=120, blank=True, default="")
    # Plan the user is paying for right now (set at checkout, applied on the
    # webhook, then cleared).
    pending_plan_slug = models.CharField(max_length=50, blank=True, default="")
    # Billing interval of the CURRENT period, and the one being purchased. Kept
    # on the subscription rather than the plan so the same tier can be sold both
    # ways, and so switching interval doesn't need a different plan row.
    interval = models.CharField(max_length=10, choices=Interval.choices, default=Interval.WEEKLY)
    pending_interval = models.CharField(max_length=10, blank=True, default="")
    # A validated promo code carried from checkout to activation, because the
    # payment confirms out of band (Bachs webhook / settle poll) long after the
    # code was entered. Set only when it validated at checkout; read once at
    # activation to stretch the period, then cleared by start_period.
    pending_promo = models.CharField(max_length=40, blank=True, default="")

    def _deadline(self):
        """End of the current access window: the trial end while trialing,
        otherwise the paid period end."""
        return self.trial_end if self.status == self.Status.TRIALING else self.period_end

    def access_state(self):
        """Whether this workspace can use the app, and why.

        Weekly model: access lasts until the period end (or trial end) and then
        LOCKS until renewed — "7 days of access, renew when it runs out".

        active / trialing + in-window -> full access, with days_left
        expired (period_ended / trial_expired) -> locked
        canceled -> locked
        """
        now = timezone.now()
        if self.status == self.Status.CANCELED:
            return {"locked": True, "reason": "canceled", "trial_end": self.trial_end,
                    "deadline": self.period_end, "days_left": 0}
        deadline = self._deadline()
        active_reason = "trialing" if self.status == self.Status.TRIALING else "active"
        expired_reason = "trial_expired" if self.status == self.Status.TRIALING else "period_ended"
        if deadline and now < deadline:
            days_left = max(0, int((deadline - now).total_seconds() // 86400))
            return {"locked": False, "reason": active_reason, "trial_end": self.trial_end,
                    "deadline": deadline, "days_left": days_left}
        return {"locked": True, "reason": expired_reason, "trial_end": self.trial_end,
                "deadline": deadline, "days_left": 0}

    @property
    def period_days(self) -> int:
        return INTERVAL_DAYS.get(self.interval, PERIOD_DAYS)

    def current_period(self):
        start = self.period_start or self.created_at or timezone.now()
        end = self.period_end or (start + timedelta(days=self.period_days))
        return start, end

    def start_period(self, plan, interval: str | None = None, period_multiplier: int = 1):
        """Apply a purchase / renewal / tier change with day-rollover: any unused
        days on the current window carry into the new period, so renewing early,
        switching tier or moving weekly<->monthly never loses time. Marks the
        sub ACTIVE. `interval` defaults to whatever they're already on.

        period_multiplier stretches the new period — 2 for the Black Friday
        "double period" promo. It multiplies only the freshly bought time, never
        the rolled-over remainder (that was already paid for at 1x), so a promo
        can't be farmed by renewing early over and over."""
        now = timezone.now()
        deadline = self._deadline()
        remaining = (deadline - now) if (deadline and deadline > now) else timedelta(0)
        mult = max(1, int(period_multiplier or 1))
        self.plan = plan
        self.interval = interval or self.interval or Interval.WEEKLY
        self.status = self.Status.ACTIVE
        self.period_start = now
        self.period_end = now + timedelta(days=self.period_days * mult) + remaining
        self.pending_plan_slug = ""
        self.pending_interval = ""
        self.pending_promo = ""


# Trial caps: while a workspace is on the free trial it may protect only a
# limited number of sites/campaigns, and cannot create short links at all.
TRIAL_MAX_WEBSITES = 1
TRIAL_MAX_CAMPAIGNS = 1


# Free/trial workspaces get a daily notification allowance, same mechanism as
# paid plans — just a smaller number that resets each day.
FREE_NOTIFY_DAILY = 500


def notify_quota(organization_id) -> dict:
    """The notification allowance for this workspace, per day.

    Returns {"mode": "daily", "limit": int}. Paid+active -> the plan's daily
    limit (0 = unlimited). Everyone else (trial, lapsed, no sub) -> FREE_NOTIFY_DAILY.
    """
    sub = Subscription.objects.filter(organization_id=organization_id).select_related("plan").first()
    if _paid_active(sub):
        return {"mode": "daily", "limit": sub.plan.notify_daily_limit}
    return {"mode": "daily", "limit": FREE_NOTIFY_DAILY}


def is_on_trial(organization_id) -> bool:
    sub = Subscription.objects.filter(organization_id=organization_id).first()
    return bool(sub and sub.status == Subscription.Status.TRIALING)


def _paid_active(sub) -> bool:
    """An active paid subscription still inside its weekly period."""
    return bool(sub and sub.status == Subscription.Status.ACTIVE
                and sub.period_end and timezone.now() < sub.period_end)


def redirects_available() -> bool:
    """Whether the redirect service can run at all.

    Short links are served exclusively from SHORT_DOMAIN. If that domain is
    unset — never configured, or withdrawn because it was suspended or
    blocklisted — the service is OFF for everyone. It must never quietly fall
    back to the main domain: the point of the separate domain is that abuse
    lands there and not on the brand.
    """
    from apps.links.models import ShortDomain
    return ShortDomain.objects.filter(active=True, verified_at__isnull=False,
                                      organization__isnull=True).exists()


def link_shortener_enabled(organization_id) -> bool:
    """Redirection (short links) is included on every paid tier, but NOT on
    the free trial — payment gates it to deter abuse. The count of links is then
    capped per tier (see redirect_limit)."""
    if not redirects_available():
        return False
    sub = Subscription.objects.filter(organization_id=organization_id).select_related("plan").first()
    return _paid_active(sub)


def is_pro(organization_id) -> bool:
    """True when the workspace is on an ACTIVE Pro plan (weekly or monthly).

    Gates the Pro-only *perks*: the uncapped redirect allowance on a BYOD domain,
    and private domains. Note it no longer gates ACCESS to bring-your-own-domain
    itself — that moved to any paid plan (link_shortener_enabled), because
    running redirects on your own domain is what makes them deliverable in email
    and holding that back for the top tier hurt the honest customers it helps."""
    sub = Subscription.objects.filter(organization_id=organization_id).select_related("plan").first()
    return bool(_paid_active(sub) and sub.plan and sub.plan.slug == "pro")


def redirect_limit(organization_id) -> int:
    """How many short links (redirects) this org may have: 0 while unpaid, else
    the plan's cap. (No tier is unlimited in the weekly model.)"""
    sub = Subscription.objects.filter(organization_id=organization_id).select_related("plan").first()
    if not _paid_active(sub):
        return 0
    return sub.plan.redirects_for(sub.interval)


def website_limit(organization_id) -> int:
    """Effective website/domain cap (0 = unlimited). Trial caps at 1; a paid
    plan uses its cap for the interval it's on."""
    sub = Subscription.objects.filter(organization_id=organization_id).select_related("plan").first()
    if not sub or sub.status == Subscription.Status.TRIALING:
        return TRIAL_MAX_WEBSITES
    return sub.plan.websites_for(sub.interval)


def campaign_limit(organization_id) -> int:
    """Effective campaign cap for an org (0 = unlimited)."""
    sub = Subscription.objects.filter(organization_id=organization_id).select_related("plan").first()
    if not sub or sub.status == Subscription.Status.TRIALING:
        return TRIAL_MAX_CAMPAIGNS
    return sub.plan.max_campaigns


class BtcPayment(models.Model):
    """A direct-Bitcoin payment a customer says they've made, awaiting an admin's
    confirmation of receipt.

    This is the manual-settlement path for a wallet Bachs doesn't handle. It is
    deliberately NOT self-activating: creating one records an intent and shows
    the customer the address and amount, and nothing about the plan changes
    until an admin confirms the coins actually arrived. Confirmation then runs
    the exact same activation the card/crypto paths use (_activate), so a
    BTC-paid plan is indistinguishable afterwards — same rollover, same engine
    restore, same referral payout keyed on this payment's id.

    The amount is stored in USD, as quoted at request time, because that is the
    figure the admin reconciles against the received coins. Storing a BTC amount
    would pin a price that has moved by the time anyone looks.
    """

    class Status(models.TextChoices):
        PENDING = "pending", "Awaiting confirmation"
        CONFIRMED = "confirmed", "Confirmed — plan activated"
        REJECTED = "rejected", "Rejected"

    organization = models.ForeignKey(Organization, on_delete=models.CASCADE,
                                     related_name="btc_payments")
    # Snapshotted by slug + interval, not a plan FK alone: a plan's price or
    # availability can change between request and confirmation, and the admin is
    # confirming what the customer was quoted, not today's catalogue.
    class Kind(models.TextChoices):
        PLAN = "plan", "Plan subscription"
        PRIVATE_DOMAIN = "private_domain", "Private domain"

    kind = models.CharField(max_length=20, choices=Kind.choices,
                            default=Kind.PLAN, db_index=True)
    # Null for a private-domain payment, which has no plan or interval. A plan
    # payment is snapshotted by slug + interval (see the class docstring).
    plan = models.ForeignKey("billing.Plan", on_delete=models.PROTECT, null=True,
                             blank=True, related_name="btc_payments")
    interval = models.CharField(max_length=10, default=WEEKLY, blank=True)
    # A private-domain payment snapshots its target here, so an admin confirm can
    # create and fulfil the purchase without the customer choosing again. The
    # app-refs are strings so billing keeps no import-time dependency on links.
    pd_renew_domain = models.ForeignKey(
        "links.ShortDomain", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="+")
    pd_requested_domain = models.ForeignKey(
        "links.ShortDomain", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="+")
    pd_requested_host = models.CharField(max_length=253, blank=True, default="")
    amount_usd = models.DecimalField(max_digits=10, decimal_places=2)
    # The address shown to this customer, captured so the record is self-contained
    # even if BTC_PAYMENT_ADDRESS is later rotated.
    address = models.CharField(max_length=120)
    status = models.CharField(max_length=10, choices=Status.choices,
                              default=Status.PENDING, db_index=True)
    # Optional reference the customer can supply (a txid) and the admin checks.
    tx_reference = models.CharField(max_length=200, blank=True)
    admin_note = models.CharField(max_length=300, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                   on_delete=models.SET_NULL, related_name="+")
    reviewed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                    on_delete=models.SET_NULL, related_name="+")
    reviewed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["organization", "status"])]

    def __str__(self):
        what = self.plan_id if self.kind == self.Kind.PLAN else (
            self.pd_requested_host or "private domain")
        return f"BTC ${self.amount_usd} {what} ({self.status})"


class PaymentRecord(models.Model):
    """One row per payment that really changed hands and granted access.

    Written by views._activate at the moment a paid activation succeeds (the
    Bachs webhook, the settle-on-return poll, or a confirmed BTC payment).
    Before this existed a card payment left no durable row of its own, so there
    was nothing to issue a receipt or proof of fulfilment from.

    Never written for comps, wallet-credit renewals or the free tier: those
    carry no paid_ref, because no money reached the gateway.

    Rows can also be added by hand in admin for payments made before this
    existed, typed from the gateway's own dashboard. Amount and date should
    come from there, not be estimated.
    """
    class Provider(models.TextChoices):
        BACHS = "bachs", "Bachs"
        BTC = "btc", "Bitcoin"
        OTHER = "other", "Other"

    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name="payment_records")
    provider = models.CharField(max_length=10, choices=Provider.choices, default=Provider.BACHS)
    # The gateway's id for this payment (Bachs checkout session, "btc:<id>").
    reference = models.CharField(max_length=160, unique=True)
    plan_name = models.CharField(max_length=80)
    interval = models.CharField(max_length=10, choices=Interval.choices, default=Interval.WEEKLY)
    amount_usd = models.DecimalField(max_digits=10, decimal_places=2)
    paid_at = models.DateTimeField(default=timezone.now, db_index=True)
    # The access this payment bought, as granted.
    access_start = models.DateTimeField(null=True, blank=True)
    access_end = models.DateTimeField(null=True, blank=True)
    promo_code = models.CharField(max_length=40, blank=True)
    notes = models.CharField(max_length=300, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-paid_at"]

    def __str__(self):
        return f"{self.organization} · {self.plan_name} · ${self.amount_usd} · {self.paid_at:%Y-%m-%d}"
