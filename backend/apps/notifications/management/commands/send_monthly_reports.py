"""Email each workspace its monthly protection report.

Run on the 1st of each month from host cron (see deploy/README.md). It covers
the previous full calendar month (UTC) and is safe to re-run: a ReportDelivery
row per (workspace, person, month, kind) stops anyone being emailed twice.

Skipped, on purpose: workspaces whose plan or trial has lapsed, workspaces with
no traffic that month (a report of zeros is noise) and anyone who opted out of
the monthly report (its own switch, separate from the weekly one).
"""
from django.core.management.base import BaseCommand
from django.db import IntegrityError

from apps.analytics import weekly_report as wr
from apps.analytics.weekly_send import send_to
from apps.billing.entitlements import workspace_locked
from apps.notifications.models import ReportDelivery
from apps.organizations.models import Organization, OrganizationMember

KIND = "monthly"


class Command(BaseCommand):
    help = "Send the monthly protection report to workspace members."

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true", help="Report who would be emailed; send nothing.")
        parser.add_argument("--org", type=int, help="Only this organization id.")

    def handle(self, *args, dry_run=False, org=None, **opts):
        start, end = wr.month_window()
        orgs = Organization.objects.all()
        if org:
            orgs = orgs.filter(pk=org)
        sent = skipped = 0
        for o in orgs.iterator():
            if workspace_locked(o.id):
                skipped += 1
                continue
            report = wr.build_report(o.id, start, end, unit="month")
            if not report["has_traffic"]:
                skipped += 1
                continue
            for m in OrganizationMember.objects.filter(organization=o).select_related("user"):
                u = m.user
                if not wr.wants_report(u, wr.MONTHLY_PREF_KEY):
                    continue
                if ReportDelivery.objects.filter(organization=o, user=u, period_end=end.date(), kind=KIND).exists():
                    continue
                if dry_run:
                    self.stdout.write(f"would send: {o.name} -> {u.email}")
                    sent += 1
                    continue
                if send_to(u, report):
                    try:
                        ReportDelivery.objects.create(organization=o, user=u, period_end=end.date(), kind=KIND)
                    except IntegrityError:
                        pass
                    sent += 1
        self.stdout.write(self.style.SUCCESS(
            f"{'would send' if dry_run else 'sent'} {sent}; skipped {skipped} workspace(s)"))
