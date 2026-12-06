"""The one number the marketing site may quote about our customer base.

Social proof is only worth anything if it is true on the day somebody reads it,
so the figure is computed, not typed into a template. Three choices keep it
defensible:

  * "Paying" means an ACTIVE subscription, inside its paid window, on a plan
    that costs money, owned by someone who is not our own staff. Trials do not
    count, and neither does a lapsed customer who has not been cleaned up yet.
  * It is rounded DOWN to the nearest ten, so the page can only ever
    under-state ("60+" when there are 67), never over-state.
  * Below ten it is withheld entirely: "3+ paying customers" is a negative.

Known limit: a plan an admin granted by hand (grant_plan) is also an active
paid-tier subscription and is counted. Review the raw figure with
`manage.py paying_count` before relying on the rounded one.
"""
from django.core.cache import cache
from django.utils import timezone

CACHE_KEY = "public_stats.paying"
TTL = 600   # seconds
FLOOR = 10  # withhold below this


def paying_customers_raw() -> int:
    from .models import Subscription
    return (Subscription.objects
            .filter(status=Subscription.Status.ACTIVE, period_end__gt=timezone.now(),
                    plan__price__gt=0)
            .exclude(organization__owner__is_staff=True)
            .exclude(organization__owner__is_superuser=True)
            .count())


def round_down(n: int):
    """60+ for 67; None when there is not yet a number worth publishing."""
    return (n // 10) * 10 if n >= FLOOR else None


def public_paying_count():
    cached = cache.get(CACHE_KEY, "miss")
    if cached != "miss":
        return cached
    value = round_down(paying_customers_raw())
    cache.set(CACHE_KEY, value, TTL)
    return value
