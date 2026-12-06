"""Flag existing subscriptions as comps (or clear the flag).

Needed once, for grants made before the `comped` flag existed. Match by the
workspace owner's email or by organization id:

    python manage.py mark_comped graciousfx@gmail.com 12 --dry-run
    python manage.py mark_comped graciousfx@gmail.com 12
    python manage.py mark_comped graciousfx@gmail.com --unmark

A comped workspace keeps its plan and access exactly as before. The flag only
stops it being counted as a paying customer on the website.
"""
from django.core.management.base import BaseCommand, CommandError
from django.db.models import Q

from apps.billing.models import Subscription


class Command(BaseCommand):
    help = "Mark subscriptions (by owner email or organization id) as comped."

    def add_arguments(self, parser):
        parser.add_argument("who", nargs="+", help="Owner email addresses and/or organization ids.")
        parser.add_argument("--unmark", action="store_true", help="Clear the comped flag instead.")
        parser.add_argument("--dry-run", action="store_true", help="Show what would change; change nothing.")

    def handle(self, *args, who, unmark=False, dry_run=False, **opts):
        q = Q()
        for w in who:
            q |= Q(organization_id=int(w)) if w.isdigit() else Q(organization__owner__email__iexact=w)
        subs = list(Subscription.objects.filter(q).select_related("organization__owner", "plan"))
        found = {s.organization.owner.email.lower() for s in subs} | {str(s.organization_id) for s in subs}
        missing = [w for w in who if w.lower() not in found]
        if missing:
            raise CommandError(f"No subscription found for: {', '.join(missing)}. Nothing was changed.")
        target = not unmark
        for s in subs:
            self.stdout.write(f"{'would set' if dry_run else 'set'} comped={target}: "
                              f"{s.organization.name} | {s.organization.owner.email} | {s.plan.slug} {s.status}")
            if not dry_run:
                s.comped = target
                s.save(update_fields=["comped"])
        self.stdout.write(self.style.SUCCESS(f"{len(subs)} subscription(s) {'would be ' if dry_run else ''}updated"))
