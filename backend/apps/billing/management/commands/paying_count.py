"""Show the customer-count figures, and what the website will publish, before
you trust it. Compare the ever-paid number with the Bachs dashboard."""
from django.conf import settings
from django.core.management.base import BaseCommand

from apps.billing.models import Subscription
from apps.billing.public_stats import currently_active_raw, ever_paid_raw, round_down


class Command(BaseCommand):
    help = "Print paying-customer figures and what the website will publish."

    def handle(self, *args, **opts):
        ever, now = ever_paid_raw(), currently_active_raw()
        shown = round_down(ever)
        on = getattr(settings, "PUBLIC_CUSTOMER_COUNT", False)
        self.stdout.write(f"currently active (in paid window, paid plan, non-staff): {now}")
        self.stdout.write(f"ever paid (active/canceled, paid plan, non-staff):       {ever}")
        comps = Subscription.objects.filter(comped=True).count()
        self.stdout.write(f"flagged as comps (excluded from both): {comps}")
        self.stdout.write("  (grants made before the comped flag existed are NOT flagged: use mark_comped, "
                          "and check the rest against Bachs)")
        self.stdout.write(f"website would show: {f'{shown}+ customers have paid' if shown else 'nothing (below 10)'}")
        self.stdout.write(f"PUBLIC_CUSTOMER_COUNT: {'ON' if on else 'OFF - nothing is published'}")
