"""Agency plan: one paid subscription covering up to MAX_WORKSPACES workspaces.

How it works, and why it is built this way. Subscriptions are one-per-workspace
and dozens of checks read them (access, limits, redirects, retention). Rather
than teach all of those about a second kind of subscription, the paid Agency
subscription sits on one of the owner's workspaces (the parent) and the owner's
other workspaces get a MIRROR of it: same plan, same interval, same period
dates, `covered_by` pointing at the parent. Everything downstream then just
works, and expiry follows automatically because the dates are identical.

Rules:
  * Only workspaces the payer OWNS are covered (never ones they merely belong to).
  * At most MAX_WORKSPACES in total, the parent included, oldest first.
  * A workspace that already has its OWN paid plan keeps it and does not use a
    slot: a paid plan is never overwritten.
  * Mirrors earn nothing: no referral payout and they are not counted as customers.
"""
from django.utils import timezone

AGENCY_SLUG = "agency"
MAX_WORKSPACES = 10


def _parent_for(user):
    from .models import Subscription
    return (Subscription.objects
            .select_related("plan", "organization")
            .filter(plan__slug=AGENCY_SLUG, covered_by__isnull=True,
                    status=Subscription.Status.ACTIVE, period_end__gt=timezone.now(),
                    organization__owner=user)
            .order_by("-period_end").first())


def _is_paid_plan(plan) -> bool:
    return bool(plan.price > 0 or plan.price_monthly > 0 or plan.price_yearly > 0)


def _has_own_paid_plan(sub, now) -> bool:
    """An active, in-window paid plan the workspace holds in its own right."""
    return bool(sub.covered_by_id is None
                and sub.status == sub.Status.ACTIVE
                and sub.period_end and sub.period_end > now
                and _is_paid_plan(sub.plan))


def sync_agency(parent) -> dict:
    """Mirror `parent` onto the owner's other workspaces, up to the cap."""
    from apps.organizations.models import Organization
    from .models import Plan, Subscription
    from .views import restore_org

    now = timezone.now()
    owner_id = parent.organization.owner_id
    others = (Organization.objects.filter(owner_id=owner_id)
              .exclude(pk=parent.organization_id).order_by("created_at"))
    slots = MAX_WORKSPACES - 1
    covered = 0
    basic = Plan.objects.filter(slug="basic").first()
    for org in others:
        if covered >= slots:
            break
        sub = Subscription.objects.filter(organization=org).select_related("plan").first()
        if sub is None:
            if basic is None:
                continue
            sub = Subscription.objects.create(organization=org, plan=basic)
        if sub.covered_by_id not in (None, parent.pk):
            continue                      # covered by a different agency subscription
        if _has_own_paid_plan(sub, now):
            continue                      # keeps what it paid for; takes no slot
        sub.plan = parent.plan
        sub.status = Subscription.Status.ACTIVE
        sub.interval = parent.interval
        sub.period_start = parent.period_start
        sub.period_end = parent.period_end
        sub.trial_end = None
        sub.covered_by = parent
        sub.save(update_fields=["plan", "status", "interval", "period_start", "period_end",
                                "trial_end", "covered_by"])
        restore_org(org.id)               # put the engine keys back right away
        covered += 1
    return {"covered": covered + 1, "limit": MAX_WORKSPACES}


def sync_for_owner(user) -> dict | None:
    """Re-sync after something changed (a workspace was created). No-op unless
    this user holds an active Agency subscription."""
    parent = _parent_for(user)
    return sync_agency(parent) if parent else None


def status_for(user) -> dict:
    """What the Clients page shows: is there an agency plan, and how full is it."""
    from apps.organizations.models import Organization
    parent = _parent_for(user)
    if not parent:
        return {"active": False, "covered": 0, "limit": MAX_WORKSPACES, "owned": 0, "period_end": None}
    from .models import Subscription
    covered = 1 + Subscription.objects.filter(covered_by=parent).count()
    return {"active": True, "covered": covered, "limit": MAX_WORKSPACES,
            "owned": Organization.objects.filter(owner=user).count(),
            "period_end": parent.period_end}


def can_buy(user, org) -> bool:
    """Only a workspace's owner may buy Agency for it: it extends to everything
    that person owns, so an invited admin must not be able to commit the owner."""
    return org.owner_id == user.id
