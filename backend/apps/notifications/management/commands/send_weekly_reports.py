"""Email each workspace its weekly protection report.

Run once a week from host cron (Monday morning UTC; see deploy/README.md). It
covers the last 7 full UTC days and is safe to re-run: a ReportDelivery row per
(workspace, person, week) stops anyone being emailed twice.

Skipped, on purpose: workspaces whose plan or trial has lapsed (we do not
market a paused product to someone who is not using it), workspaces with no
traffic that week (a report of zeros is noise), and anyone who opted out.
"""
from django.core.management.base import BaseCommand
from django.db import IntegrityError

from apps.analytics import weekly_report as wr
from apps.analytics.weekly_send import send_to
from apps.billing.entitlements import workspace_locked
from apps.notifications.models import ReportDelivery
from apps.organizations.models import Organization, OrganizationMember


class Command(BaseCommand):
    help = "Send the weekly protection report to workspace members."

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true", help="Report who would be emailed; send nothing.")
        parser.add_argument("--org", type=int, help="Only this organization id.")

    def handle(self, *args, dry_run=False, org=None, **opts):
        start, end = wr.week_window()
        orgs = Organization.objects.all()
        if org:
            orgs = orgs.filter(pk=org)
        sent = skipped = 0
        for o in orgs.iterator():
            if workspace_locked(o.id):
                skipped += 1
                continue
            report = wr.build_report(o.id, start, end)
            if not report["has_traffic"]:
                skipped += 1
                continue
            members = (OrganizationMember.objects.filter(organization=o).select_related("user"))
            for m in members:
                u = m.user
                if not wr.wants_report(u):
                    continue
                if ReportDelivery.objects.filter(organization=o, user=u, period_end=end.date()).exists():
                    continue
                if dry_run:
                    self.stdout.write(f"would send: {o.name} -> {u.email}")
                    sent += 1
                    continue
                if send_to(u, report):
                    try:
                        ReportDelivery.objects.create(organization=o, user=u, period_end=end.date())
                    except IntegrityError:
                        pass
                    sent += 1
        self.stdout.write(self.style.SUCCESS(
            f"{'would send' if dry_run else 'sent'} {sent}; skipped {skipped} workspace(s)"))
