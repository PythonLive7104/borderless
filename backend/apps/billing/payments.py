"""Writing PaymentRecord rows when real money is confirmed."""
import logging
from decimal import Decimal

from django.utils import timezone

log = logging.getLogger(__name__)


def record_payment(sub, plan, interval, paid_ref, promo=""):
    """Idempotently store a paid activation. Never raises.

    The Bachs webhook and the settle poll can both confirm the same payment, so
    this is keyed on the reference: the second call finds the first row.
    Failure here must not undo an activation the customer has already paid for.
    """
    from .models import PaymentRecord
    try:
        interval = interval or sub.interval
        provider, amount = PaymentRecord.Provider.BACHS, Decimal(plan.price_for(interval))
        if paid_ref.startswith("btc:"):
            from .models import BtcPayment
            provider = PaymentRecord.Provider.BTC
            bp = BtcPayment.objects.filter(pk=paid_ref.split(":", 1)[1]).first()
            if bp is not None:
                amount = bp.amount_usd       # what was actually quoted and received
        obj, created = PaymentRecord.objects.get_or_create(
            reference=paid_ref,
            defaults=dict(
                organization=sub.organization, provider=provider, plan_name=plan.name,
                interval=interval, amount_usd=amount, paid_at=timezone.now(),
                access_start=sub.period_start, access_end=sub.period_end, promo_code=promo or ""),
        )
        return obj
    except Exception:  # noqa: BLE001
        log.exception("could not record payment %r for org=%s", paid_ref, getattr(sub, "organization_id", "?"))
        return None
