"""Partner programme operations: apply, earn, report, pay.

Rules live here so checkout, the dashboard and the admin cannot disagree:

  * Only an APPROVED partner earns. A pending, rejected or suspended partner's
    referrals simply behave like ordinary referrals (wallet credit).
  * A commission is created from a REAL payment (a Bachs session / BTC invoice),
    never from spending wallet credit, and exactly once per payment
    (`source_ref` is unique).
  * Commissions stop after PARTNER_COMMISSION_MONTHS from the customer's signup
    (0 = no limit).
  * A partner earns nothing on a customer who shares a workspace with them, so
    paying yourself through a second account in your own workspace earns nothing.
  * Every commission waits PARTNER_HOLD_DAYS (the refund window) before it is
    payable, and staff can void it (refund, fraud) until it has been paid.
"""
import logging
import re
from datetime import timedelta

from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import Sum
from django.utils import timezone

from .models import Partner, PartnerCommission, PartnerPayout, Referral, wallet_for

log = logging.getLogger("referrals")


# Payout methods partners can choose. The NETWORK is part of the method on
# purpose: sending USDT on the wrong chain is usually unrecoverable, so the
# partner must name one, and the address is checked against that network's format.
PAYOUT_METHODS = {
    "btc": ("Bitcoin (BTC)", re.compile(r"^(bc1[a-z0-9]{25,62}|[13][a-km-zA-HJ-NP-Z1-9]{25,34})$")),
    "eth": ("Ethereum (ETH)", re.compile(r"^0x[a-fA-F0-9]{40}$")),
    "usdt_trc20": ("Tether USDT (TRC-20 / Tron)", re.compile(r"^T[1-9A-HJ-NP-Za-km-z]{33}$")),
    "usdc_erc20": ("USD Coin USDC (ERC-20 / Ethereum)", re.compile(r"^0x[a-fA-F0-9]{40}$")),
    "ltc": ("Litecoin (LTC)", re.compile(r"^(ltc1[a-z0-9]{25,62}|[LM3][a-km-zA-HJ-NP-Z1-9]{25,34})$")),
}


def payout_method_options() -> list[dict]:
    return [{"value": k, "label": v[0]} for k, v in PAYOUT_METHODS.items()]


def payout_label(method: str) -> str:
    return PAYOUT_METHODS[method][0] if method in PAYOUT_METHODS else (method or "")


def clean_payout(method: str, details: str) -> tuple[str, str]:
    """Validate a payout choice. Blank/blank is allowed (set it later); a method
    needs an address and an address needs a method. Raises ValueError with a
    message safe to show the partner."""
    method, details = (method or "").strip(), (details or "").strip()
    if not method and not details:
        return "", ""
    if method not in PAYOUT_METHODS:
        raise ValueError("Choose one of the listed cryptocurrencies.")
    if not details:
        raise ValueError("Enter your wallet address for the chosen network.")
    if not PAYOUT_METHODS[method][1].match(details):
        raise ValueError(f"That doesn't look like a valid {PAYOUT_METHODS[method][0]} address. "
                         "Check the network and copy the address again.")
    return method, details


def hold_days() -> int:
    return int(getattr(settings, "PARTNER_HOLD_DAYS", 30))


def commission_months() -> int:
    return int(getattr(settings, "PARTNER_COMMISSION_MONTHS", 12))


def min_payout_cents() -> int:
    return int(getattr(settings, "PARTNER_MIN_PAYOUT_USD", 50)) * 100


def default_percent() -> int:
    return int(getattr(settings, "PARTNER_COMMISSION_PERCENT", 20))


def program_terms() -> dict:
    """What the public page and dashboard quote. One source, so they never drift."""
    return {
        "percent": default_percent(),
        "months": commission_months(),
        "hold_days": hold_days(),
        "min_payout_usd": min_payout_cents() // 100,
        "payout_methods": payout_method_options(),
    }


def partner_for(user) -> Partner | None:
    return Partner.objects.filter(user=user).first()


def apply(user, *, display_name, kind, website="", audience="", payout_method="",
          payout_details="") -> Partner:
    """Create or update an application. A rejected applicant may re-apply; an
    approved or suspended partner may not overwrite their standing."""
    existing = partner_for(user)
    if existing and existing.status in (Partner.Status.APPROVED, Partner.Status.SUSPENDED):
        raise ValueError("You are already a partner.")
    payout_method, payout_details = clean_payout(payout_method, payout_details)
    fields = dict(display_name=display_name.strip()[:120], kind=kind,
                  website=website.strip(), audience=audience.strip()[:2000],
                  payout_method=payout_method, payout_details=payout_details)
    if existing:
        for k, v in fields.items():
            setattr(existing, k, v)
        existing.status = Partner.Status.PENDING
        existing.save()
        notify_application(existing)
        return existing
    wallet_for(user)        # makes sure the partner has a referral code
    created = Partner.objects.create(user=user, **fields)
    notify_application(created)
    return created


def _operator_inbox() -> str:
    return (getattr(settings, "PARTNER_NOTIFY_EMAIL", "")
            or getattr(settings, "ABUSE_NOTIFY_EMAIL", "")
            or getattr(settings, "ABUSE_EMAIL", ""))


def notify_application(partner: Partner) -> None:
    """Tell the operator someone applied, so applications don't sit unseen.

    Never raises: a mail problem must not fail the applicant's request."""
    to = _operator_inbox()
    if not to:
        return
    try:
        from django.core.mail import send_mail
        send_mail(
            f"[partner application] {partner.display_name}",
            (f"Name:     {partner.display_name}\n"
             f"Account:  {partner.user.email}\n"
             f"Type:     {partner.get_kind_display()}\n"
             f"Website:  {partner.website or '-'}\n\n"
             f"How they would introduce TryNoBot:\n{partner.audience}\n\n"
             f"Review: {settings.FRONTEND_URL.rstrip('/')}/admin/referrals/partner/{partner.pk}/change/"),
            settings.DEFAULT_FROM_EMAIL, [to], fail_silently=True)
    except Exception:  # pragma: no cover - defensive
        log.exception("could not send partner application alert")


def notify_decision(partner: Partner) -> None:
    """Email the applicant when they are approved or declined."""
    if not partner.user.email:
        return
    front = settings.FRONTEND_URL.rstrip("/")
    if partner.status == Partner.Status.APPROVED:
        subject = "Your TryNoBot partner application was approved"
        body = (f"Hi {partner.display_name},\n\nYour application was approved. Your personal link and "
                f"dashboard are here:\n{front}/dashboard/partner\n\n"
                "Add your payout address there so we can pay you when you reach the minimum.")
    elif partner.status == Partner.Status.REJECTED:
        subject = "About your TryNoBot partner application"
        body = (f"Hi {partner.display_name},\n\nThanks for applying. We couldn't approve this application "
                f"right now. You're welcome to update it and apply again from {front}/dashboard/partner.")
    else:
        return
    try:
        from django.core.mail import send_mail
        send_mail(subject, body, settings.DEFAULT_FROM_EMAIL, [partner.user.email], fail_silently=True)
    except Exception:  # pragma: no cover - defensive
        log.exception("could not send partner decision email")


def _shares_workspace(partner_user, payer) -> bool:
    from apps.organizations.models import OrganizationMember
    mine = OrganizationMember.objects.filter(user=partner_user).values("organization_id")
    return OrganizationMember.objects.filter(user=payer, organization_id__in=mine).exists()


def partner_for_referral(referral: Referral) -> Partner | None:
    p = Partner.objects.filter(user_id=referral.referrer_id,
                               status=Partner.Status.APPROVED).first()
    return p


def record_commission(partner: Partner, referral: Referral, source_ref: str,
                      amount_cents: int, note: str = "") -> PartnerCommission | None:
    """Create the commission for one real payment, or None if none is owed.

    Safe to call twice for the same payment: the second call is a no-op.
    """
    if not source_ref or amount_cents <= 0:
        return None
    months = commission_months()
    if months and referral.created_at < timezone.now() - timedelta(days=30 * months):
        return None
    if _shares_workspace(partner.user, referral.referred):
        log.info("partner: skipped commission, shared workspace partner=%s payer=%s",
                 partner.id, referral.referred_id)
        return None
    pct = partner.percent
    cents = amount_cents * pct // 100
    if cents <= 0:
        return None
    try:
        with transaction.atomic():
            c = PartnerCommission.objects.create(
                partner=partner, referral=referral, source_ref=source_ref[:160],
                payment_cents=amount_cents, percent=pct, commission_cents=cents,
                eligible_at=timezone.now() + timedelta(days=hold_days()), note=note[:200])
    except IntegrityError:
        log.info("partner: duplicate commission suppressed for %r", source_ref)
        return None
    referral.reward_count += 1
    if referral.first_reward_at is None:
        referral.first_reward_at = timezone.now()
    referral.save(update_fields=["reward_count", "first_reward_at"])
    log.info("partner: partner=%s earned %d cents on %r", partner.id, cents, source_ref)
    return c


def payable_qs(partner: Partner):
    return partner.commissions.filter(status=PartnerCommission.Status.PENDING,
                                      eligible_at__lte=timezone.now())


def _sum(qs) -> int:
    return qs.aggregate(s=Sum("commission_cents"))["s"] or 0


def totals(partner: Partner) -> dict:
    now = timezone.now()
    pending = partner.commissions.filter(status=PartnerCommission.Status.PENDING)
    return {
        "earned_cents": _sum(partner.commissions.exclude(status=PartnerCommission.Status.VOID)),
        "holding_cents": _sum(pending.filter(eligible_at__gt=now)),
        "payable_cents": _sum(pending.filter(eligible_at__lte=now)),
        "paid_cents": _sum(partner.commissions.filter(status=PartnerCommission.Status.PAID)),
    }


@transaction.atomic
def create_payout(partner: Partner, *, reference="", note="") -> PartnerPayout | None:
    """Settle everything currently payable, if it reaches the minimum.

    Recorded by staff AFTER they have sent the money; this only does the
    bookkeeping, it moves no funds.
    """
    ids = list(payable_qs(partner).select_for_update().values_list("pk", flat=True))
    qs = PartnerCommission.objects.filter(pk__in=ids)
    total = _sum(qs)
    if not ids or total < min_payout_cents():
        return None
    payout = PartnerPayout.objects.create(
        partner=partner, amount_cents=total, method=payout_label(partner.payout_method),
        reference=reference[:160], note=note[:200])
    qs.update(status=PartnerCommission.Status.PAID, payout=payout)
    return payout


def _mask(email: str) -> str:
    name, _, domain = (email or "").partition("@")
    if not domain:
        return "—"
    head = name[:2] if len(name) > 2 else name[:1]
    return f"{head}{'*' * max(3, len(name) - len(head))}@{domain}"


def dashboard(user) -> dict:
    p = partner_for(user)
    terms = program_terms()
    if not p:
        return {"status": "none", "terms": terms}
    out = {"status": p.status, "terms": terms,
           "partner": {"display_name": p.display_name, "kind": p.kind, "website": p.website,
                       "audience": p.audience, "payout_method": p.payout_method,
                       "payout_method_label": payout_label(p.payout_method),
                       "payout_details": p.payout_details, "percent": p.percent,
                       "applied_at": p.applied_at}}
    if p.status in (Partner.Status.APPROVED, Partner.Status.SUSPENDED):
        refs = Referral.objects.filter(referrer=user).select_related("referred")
        out.update({
            "code": wallet_for(user).code,
            "totals": totals(p),
            "referred_count": refs.count(),
            "paying_count": refs.filter(first_reward_at__isnull=False).count(),
            "referrals": [{"masked_email": _mask(r.referred.email), "joined_at": r.created_at,
                           "has_paid": r.first_reward_at is not None, "payments": r.reward_count}
                          for r in refs.order_by("-created_at")[:100]],
            "commissions": [{"created_at": c.created_at, "payment_cents": c.payment_cents,
                             "percent": c.percent, "commission_cents": c.commission_cents,
                             "status": c.status, "eligible_at": c.eligible_at}
                            for c in p.commissions.order_by("-created_at")[:200]],
            "payouts": [{"created_at": x.created_at, "amount_cents": x.amount_cents,
                         "method": x.method, "reference": x.reference}
                        for x in p.payouts.all()[:100]],
        })
    return out
