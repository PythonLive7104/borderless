"""Hand released private domains back to the workspaces that bought them.

A private domain that was released to sellable stock (lapsed term, lapsed plan,
or a mistaken release) keeps its PrivateDomainPurchase history, so the last
workspace to buy or renew it can be identified. This gives each such domain back
to that workspace for a full 365-day term from today.

Reports by default; --apply does it. Safe to run twice: once restored, a domain
has an owner and no longer qualifies.

What it will NOT do on its own:
  * touch a domain that someone else owns now (it is not in stock any more);
  * touch stock that was never sold (no fulfilled purchase);
  * guess at domains an admin granted directly (no purchase record exists) —
    name those with --assign host=org-slug instead.

Nothing releases a domain automatically any more (enforce_private_domains only
pauses links on an expired term), so a restored domain stays with its owner. Use
this once to hand back domains that were released before that change. A restore
grants a fresh 365-day term; the owner's plan still has to be live for the links
to serve, exactly as for any private domain.
"""
from django.core.management.base import BaseCommand, CommandError

from apps.links import rentals
from apps.links.models import PrivateDomainPurchase, ShortDomain
from apps.links.purchases import period_days
from apps.organizations.models import Organization


class Command(BaseCommand):
    help = "Return released private domains to their last paying workspace (365-day term)."

    def add_arguments(self, parser):
        parser.add_argument("--apply", action="store_true",
                            help="Actually restore them. Without it, reports only.")
        parser.add_argument("--host", action="append", default=[],
                            help="Limit to this host (repeatable). Recommended: review the "
                                 "dry run, then restore the ones you confirm.")
        parser.add_argument("--assign", action="append", default=[], metavar="HOST=ORG_SLUG",
                            help="Restore a domain with no purchase record to a named workspace.")
        parser.add_argument("--quiet", action="store_true", help="Skip notifying the owners.")

    def _candidates(self, only_hosts):
        stock = ShortDomain.objects.filter(organization__isnull=True, is_shared=False, byod=False)
        if only_hosts:
            stock = stock.filter(host__in=[h.lower() for h in only_hosts])
        for d in stock.order_by("host"):
            last = (PrivateDomainPurchase.objects
                    .filter(domain=d, status=PrivateDomainPurchase.Status.FULFILLED)
                    .select_related("organization").order_by("-fulfilled_at", "-created_at").first())
            if last is not None:
                yield d, last.organization, "purchase history"

    def handle(self, *args, **opts):
        days = period_days()
        todo = list(self._candidates(opts["host"]))

        for pair in opts["assign"]:
            host, _, slug = pair.partition("=")
            d = ShortDomain.objects.filter(host__iexact=host.strip()).first()
            org = Organization.objects.filter(slug=slug.strip()).first()
            if not d or not org:
                raise CommandError(f"--assign {pair!r}: unknown domain or workspace slug")
            if d.organization_id and d.organization_id != org.id:
                raise CommandError(f"{d.host} is owned by {d.organization.slug}; release it first")
            todo.append((d, org, "named by --assign"))

        if not todo:
            self.stdout.write(self.style.SUCCESS("Nothing to restore."))
            return

        for d, org, why in todo:
            lapsed = rentals.plan_lapsed_at(org.id)
            note = "  [plan lapsed: links will not serve until they subscribe]" if lapsed else ""
            self.stdout.write(f"  {d.host:<28} -> {org.slug:<20} ({why}){note}")
            if opts["apply"]:
                rentals.grant_to_org(d, org, days=days, notify=not opts["quiet"])

        verb = "Restored" if opts["apply"] else "Would restore"
        self.stdout.write(self.style.SUCCESS(f"{verb} {len(todo)} domain(s), {days} days each."))
        if not opts["apply"]:
            self.stdout.write("Re-run with --apply to do it.")
