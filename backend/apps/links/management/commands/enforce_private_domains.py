"""Keep private-domain rentals honest: expired means paused, never taken away.

A private domain belongs to the workspace that bought it for good. This job
never releases one, whatever the state of the term or the subscription.

What it does instead, for a domain whose paid term has run out:

  * withdraws the links from the redirect engine, so nothing resolves on it until
    the owner renews (renewing republishes them — see purchases.renew). The
    same rule is enforced at the moment of publishing (sync.publish_link), so a
    link saved on an expired domain is never served either; this job is what
    switches off the links that were already live when the term ended.
  * reminds the owner by email for the first PRIVATE_GRACE_DAYS after the lapse.
    That window is now only the reminder period — it is not a countdown to
    losing the domain.

It does NOT touch a domain whose subscription lapsed but whose term is still
current: the engine already stops serving a workspace with no plan, and the
domain stays theirs.

Run it at least hourly so expired links stop promptly (see deploy/README.md);
it is idempotent, so running it more often costs nothing.

Putting a domain back on sale is an explicit operator action in the admin
("Release idle domain"); nothing automatic does it any more.
"""
from django.core.management.base import BaseCommand
from django.utils import timezone

from apps.links import rentals
from apps.links.models import ShortDomain


class Command(BaseCommand):
    help = "Pause links on lapsed private domains and remind their owners. Never releases a domain."

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true")

    def handle(self, *args, **opts):
        from django.conf import settings
        from django.core.mail import send_mail
        from apps.links.sync import publish_link

        now = timezone.now()
        dry = opts["dry_run"]
        reminded = paused = 0
        front = settings.FRONTEND_URL.rstrip("/")

        rented = ShortDomain.objects.filter(organization__isnull=False, is_shared=False
                                            ).select_related("organization")
        for d in rented:
            state = rentals.rental_state(d, now)
            # Only a lapsed TERM matters here. A lapsed subscription with a live
            # term is left alone: the domain stays theirs and the engine already
            # stops serving the workspace.
            if state not in (rentals.GRACE, rentals.RELEASABLE):
                continue

            links = list(d.links.all())
            if links:
                paused += len(links)
                if dry:
                    self.stdout.write(self.style.WARNING(
                        f"  would pause {len(links)} link(s) on {d.host} (expired "
                        f"{d.private_until:%Y-%m-%d}; stays with {d.organization.slug})"))
                else:
                    for link in links:
                        publish_link(link)      # entitlement fails while expired -> withdrawn
                    self.stdout.write(f"  paused {len(links)} link(s) on {d.host} (expired)")

            if state != rentals.GRACE:
                continue                        # reminder period is over; stay quiet
            reminded += 1
            owner = getattr(d.organization, "owner", None)
            email = getattr(owner, "email", "")
            if dry:
                self.stdout.write(f"  would remind {d.host} "
                                  f"(reminders until {d.private_grace_ends:%Y-%m-%d})")
                continue
            if email:
                send_mail(
                    f"Your private domain {d.host} has expired — renew to use it again",
                    f"The paid term on {d.host} ended on {d.private_until:%d %B %Y}, so "
                    f"your links on it are paused.\n\n"
                    f"The domain stays in your workspace — nobody else can have it. "
                    f"Renew it and your links start working again straight away.\n\n"
                    f"Renew here: {front}/dashboard/links",
                    settings.DEFAULT_FROM_EMAIL, [email], fail_silently=True)

        self.stdout.write(self.style.SUCCESS(
            f"Done. {paused} link(s) paused, {reminded} owner(s) reminded. "
            f"No domain was released."))
