"""Business metrics for the admin overview.

Every figure here has one definition, written next to it, because the numbers
this page replaced were quietly wrong (MRR summed the WEEKLY price of every
non-canceled subscription, trials and comps included). Rules:

  * "Paying" means a subscription that is ACTIVE, still inside its paid window,
    on a paid plan, not comped, not staff-owned, and not merely covered by an
    Agency subscription (only the workspace that paid counts, once).
  * MRR is the monthly equivalent of what those subscriptions pay for their
    current interval. It is a run-rate, not cash.
  * Cash collected comes from PaymentRecord, which is written only when real
    money reached the gateway. Comps and wallet-credit renewals never appear.
  * Trial conversion and "didn't renew" are approximations: plans are prepaid
    and nothing charges automatically, so there is no cancellation event, only
    a period that ends. They are labelled as approximate in the response.
"""
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.db.models import Count, Q, Sum
from django.utils import timezone

from apps.billing.models import INTERVAL_DAYS, PaymentRecord, Subscription
from apps.billing.public_stats import _non_staff
from apps.organizations.models import Organization
from apps.websites.models import Website

User = get_user_model()

RANGES = (7, 30, 90, 365)


def clamp_days(raw) -> int:
    try:
        d = int(raw)
    except (TypeError, ValueError):
        return 30
    return d if d in RANGES else 30


def monthly_equivalent(sub) -> float:
    """What this subscription pays per 30 days at its current interval."""
    days = INTERVAL_DAYS.get(sub.interval) or 7
    return sub.plan.price_for(sub.interval) / days * 30


def _paying_now(now):
    return _non_staff(Subscription.objects.filter(
        status=Subscription.Status.ACTIVE, period_end__gt=now)).select_related("plan")


def _has_paid(sub) -> bool:
    return PaymentRecord.objects.filter(organization_id=sub.organization_id).exists() or (
        sub.status == Subscription.Status.ACTIVE and not sub.comped)


def build(days: int) -> dict:
    now = timezone.now()
    since = now - timedelta(days=days)

    paying = list(_paying_now(now))
    mrr = sum(monthly_equivalent(s) for s in paying)
    by_plan, by_interval = {}, {}
    for s in paying:
        by_plan[s.plan.name] = by_plan.get(s.plan.name, 0) + 1
        by_interval[s.interval] = by_interval.get(s.interval, 0) + 1
    agency = [s for s in paying if s.plan.slug == "agency"]

    # Cash that really changed hands in the window.
    pay_qs = PaymentRecord.objects.filter(paid_at__gte=since)
    cash = pay_qs.aggregate(total=Sum("amount_usd"), n=Count("id"))

    # Trials: running now, and what became of the ones that ended in the window.
    trialing = _non_staff_trials(Subscription.objects.filter(
        status=Subscription.Status.TRIALING, trial_end__gt=now)).count()
    ended = list(_non_staff_trials(Subscription.objects.filter(
        trial_end__gte=since, trial_end__lt=now)).select_related("plan"))
    converted = sum(1 for s in ended if _has_paid(s))

    # Paid workspaces that had access at the start of the window and whose
    # period has since ended without a renewal.
    base = list(_non_staff(Subscription.objects.filter(
        period_end__gte=since, status__in=[Subscription.Status.ACTIVE, Subscription.Status.CANCELED]))
        .select_related("plan"))
    lapsed = sum(1 for s in base if s.period_end and s.period_end < now)

    sites = Website.objects.count()
    sites_live = Website.objects.filter(last_event_at__gte=since).count()
    orgs_live = Website.objects.filter(last_event_at__gte=since).values("organization").distinct().count()

    from apps.traffic.models import TrafficEvent
    ev = TrafficEvent.objects.filter(created_at__gte=since)
    ev_total = ev.count()
    flagged = ev.filter(classification__in=["suspicious", "bot", "fraud"]).count()
    blocked = ev.filter(action="block").count()

    ref = _referral_block(since)

    return {
        "days": days,
        "users": {
            "total": User.objects.count(),
            "verified": User.objects.filter(is_verified=True).count(),
            "new": User.objects.filter(date_joined__gte=since).count(),
        },
        "workspaces": {"total": Organization.objects.count(), "with_traffic": orgs_live},
        "paying": {"customers": len(paying), "mrr": round(mrr, 2),
                   "avg_per_customer": round(mrr / len(paying), 2) if paying else 0,
                   "by_plan": by_plan, "by_interval": by_interval},
        "cash": {"collected": float(cash["total"] or 0), "payments": cash["n"]},
        "trials": {"running": trialing, "ended": len(ended), "converted": converted},
        "renewals": {"had_access_at_start": len(base), "did_not_renew": lapsed},
        "agency": {"accounts": len(agency),
                   "covered_workspaces": Subscription.objects.filter(covered_by__isnull=False).count()},
        "websites": {"total": sites, "with_traffic": sites_live},
        "traffic": {"events": ev_total, "flagged": flagged, "blocked": blocked},
        "referrals": ref,
        "notes": {
            "paying": "Active, in the paid window, on a paid plan; comps, staff and Agency-covered workspaces excluded.",
            "mrr": "Monthly equivalent of each paying subscription's current interval. A run-rate, not cash.",
            "cash": "From real payment records only.",
            "trials": "Approximate: counts workspaces whose trial ended in the period and that have since paid.",
            "renewals": "Approximate: plans are prepaid and never auto-charged, so 'did not renew' means the paid period ended with no new payment.",
            "traffic": "Events recorded in the period across all workspaces.",
        },
    }


def _non_staff_trials(qs):
    return (qs.filter(comped=False, covered_by__isnull=True)
            .exclude(organization__owner__is_staff=True)
            .exclude(organization__owner__is_superuser=True))


def _referral_block(since) -> dict:
    from apps.referrals.models import (CreditEntry, Partner, PartnerCommission, PartnerPayout,
                                       Referral)
    from apps.referrals.partners import payable_qs
    earned = CreditEntry.objects.filter(kind=CreditEntry.Kind.EARNED, created_at__gte=since) \
        .aggregate(s=Sum("amount_cents"))["s"] or 0
    approved = Partner.objects.filter(status=Partner.Status.APPROVED)
    payable = sum(p_cents for p_cents in (
        payable_qs(p).aggregate(s=Sum("commission_cents"))["s"] or 0 for p in approved))
    return {
        "signups": Referral.objects.filter(created_at__gte=since).count(),
        "credit_earned": round(earned / 100, 2),
        "partners_approved": approved.count(),
        "partners_pending": Partner.objects.filter(status=Partner.Status.PENDING).count(),
        "partner_commission_in_period": round((PartnerCommission.objects
            .filter(created_at__gte=since).exclude(status=PartnerCommission.Status.VOID)
            .aggregate(s=Sum("commission_cents"))["s"] or 0) / 100, 2),
        "partner_payable_now": round(payable / 100, 2),
        "partner_paid_in_period": round((PartnerPayout.objects.filter(created_at__gte=since)
            .aggregate(s=Sum("amount_cents"))["s"] or 0) / 100, 2),
    }


def to_rows(m: dict) -> list[tuple[str, object]]:
    """Flatten the metrics for CSV export."""
    rows = [("period_days", m["days"])]

    def walk(prefix, d):
        for k, v in d.items():
            if k == "notes":
                continue
            if isinstance(v, dict):
                walk(f"{prefix}{k}.", v)
            else:
                rows.append((f"{prefix}{k}", v))
    walk("", {k: v for k, v in m.items() if k != "days"})
    return rows
