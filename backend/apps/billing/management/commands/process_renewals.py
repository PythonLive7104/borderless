"""Hourly renewals job: auto-renew from wallets, then send "expired" emails.

Order matters. Auto-renew runs FIRST, so a workspace whose wallet covers a
renewal is renewed and never gets an "expired" email at all; only the ones that
genuinely lapsed are told.

Idempotent: a renewal moves the deadline forward, and an expiry notice is keyed
on the deadline it was sent for, so running this twice in a row does nothing the
second time. Run with --dry-run first on a new deployment: the very first run
will email every workspace that expired inside the look-back window.

Schedule hourly from host cron (see deploy/README.md).
"""
from datetime import timedelta

from django.core.management.base import BaseCommand
from django.utils import timezone

from apps.billing import renewals
from apps.billing.models import Subscription
from apps.links.models import ShortDomain


class Command(BaseCommand):
    help = "Auto-renew from wallets and email workspaces whose plan has expired."

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true",
                            help="Report what would happen; renew and email nothing.")
        parser.add_argument("--max-age-days", type=int, default=7,
                            help="Only send an expiry notice for plans that ended this recently.")
        parser.add_argument("--no-email", action="store_true",
                            help="Skip the expiry emails (renewals still run).")

    def handle(self, *args, **opts):
        now = timezone.now()
        dry = opts["dry_run"]
        out = self.stdout.write
        renewed = short = notified = d_renewed = d_short = 0

        subs = (Subscription.objects.select_related("plan", "organization", "organization__owner")
                .filter(auto_renew=True, status=Subscription.Status.ACTIVE))
        for sub in subs:
            if not renewals.due_for_auto_renew(sub, now):
                continue
            if dry:
                out(f"  would auto-renew [{sub.organization.slug}] {sub.plan.slug} ({sub.interval})")
                continue
            result = renewals.auto_renew_subscription(sub, now)
            renewed += result == "renewed"
            short += result == "short"
            out(f"  [{sub.organization.slug}] auto-renew: {result}")

        domains = (ShortDomain.objects.select_related("organization", "organization__owner")
                   .filter(auto_renew=True, organization__isnull=False))
        for d in domains:
            if not renewals.due_for_domain_renewal(d, now):
                continue
            if dry:
                out(f"  would auto-renew domain {d.host}")
                continue
            result = renewals.auto_renew_domain(d, now)
            d_renewed += result == "renewed"
            d_short += result == "short"
            out(f"  {d.host} auto-renew: {result}")

        if not opts["no_email"]:
            max_age = timedelta(days=opts["max_age_days"])
            qs = Subscription.objects.select_related("plan", "organization", "organization__owner")
            for sub in qs.iterator():
                if not renewals.due_for_expiry_notice(sub, now, max_age):
                    continue
                if dry:
                    out(f"  would email expiry notice [{sub.organization.slug}] ({sub.status})")
                    continue
                if renewals.notify_expired(sub, now):
                    notified += 1
                    out(f"  [{sub.organization.slug}] expiry notice sent")

        self.stdout.write(self.style.SUCCESS(
            f"Done. Plans renewed {renewed} (short on funds {short}); "
            f"domains renewed {d_renewed} (short {d_short}); expiry emails {notified}."))
