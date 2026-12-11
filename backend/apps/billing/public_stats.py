"""The one number the marketing site may quote about our customer base.

Social proof is only worth anything if it is true on the day somebody reads it,
so the figure is computed, not typed into a template. Choices that keep it
defensible:

  * It counts customers who HAVE PAID, not who are paying today. Weekly plans
    lapse after 7 days, so "currently active" is always far below the number of
    people who bought. The wording on the site says exactly that: "customers
    have paid for", never "paying subscribers".
  * Trials never count. Staff-owned workspaces never count. Neither do comps:
    plans staff gave away are flagged `comped` and excluded.
  * It is rounded DOWN to the nearest ten, so the page can only under-state.
    Below ten it is withheld: "3+ customers" is a negative.
  * It is OFF until PUBLIC_CUSTOMER_COUNT=1 is set. See the limit below.

Known limit, and the reason for the switch: this reads subscription status. A
card payment leaves no durable per-payment row (the checkout session id is
cleared once the plan activates). Comps made from now on are flagged
automatically, but grants made BEFORE the `comped` flag existed must be marked
once with `manage.py mark_comped`. Until then the figure is an UPPER BOUND.
Compare `manage.py paying_count` against the Bachs dashboard, then enable it.
"""
from django.conf import settings
from django.core.cache import cache
from django.db.models import Q
from django.utils import timezone

CACHE_KEY = "public_stats.customers_paid"
TTL = 600   # seconds
FLOOR = 10  # withhold below this


def _non_staff(qs):
    # covered_by: workspaces mirrored from an Agency subscription are not extra
    # customers; only the one that actually paid counts.
    # "Paid" = priced on ANY interval. Agency has no weekly price, so testing the
    # weekly price alone would drop every Agency customer from the count.
    paid = Q(plan__price__gt=0) | Q(plan__price_monthly__gt=0) | Q(plan__price_yearly__gt=0)
    return (qs.filter(paid, comped=False, covered_by__isnull=True)
            .exclude(organization__owner__is_staff=True)
            .exclude(organization__owner__is_superuser=True))


def currently_active_raw() -> int:
    """Active, still inside the paid window, on a paid plan, not staff."""
    from .models import Subscription
    return _non_staff(Subscription.objects.filter(
        status=Subscription.Status.ACTIVE, period_end__gt=timezone.now())).count()


def ever_paid_raw() -> int:
    """Workspaces that reached a paid plan: active (in window or lapsed) or
    canceled afterwards. Trialing is excluded."""
    from .models import Subscription
    return _non_staff(Subscription.objects.filter(
        status__in=[Subscription.Status.ACTIVE, Subscription.Status.CANCELED])).count()


def round_down(n: int):
    """20+ for 24; None when there is not yet a number worth publishing."""
    return (n // 10) * 10 if n >= FLOOR else None


def public_customers_paid():
    if not getattr(settings, "PUBLIC_CUSTOMER_COUNT", False):
        return None
    cached = cache.get(CACHE_KEY, "miss")
    if cached != "miss":
        return cached
    value = round_down(ever_paid_raw())
    cache.set(CACHE_KEY, value, TTL)
    return value
