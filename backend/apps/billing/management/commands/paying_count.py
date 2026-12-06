"""Show the raw and public paying-customer figures, for checking before you
trust what the website says."""
from django.core.management.base import BaseCommand

from apps.billing.public_stats import paying_customers_raw, round_down


class Command(BaseCommand):
    help = "Print the paying-customer count and what the website will publish."

    def handle(self, *args, **opts):
        raw = paying_customers_raw()
        shown = round_down(raw)
        self.stdout.write(f"paying customers (active, in window, paid plan, non-staff): {raw}")
        self.stdout.write(f"website shows: {f'{shown}+' if shown else 'nothing (below 10)'}")
