"""Look for sudden traffic anomalies and alert the affected workspaces.

Run every 15 minutes from host cron (see deploy/README.md). Cheap on purpose:
one query finds the workspaces that had any traffic in the last hour, and only
those are examined. Safe to re-run: per-alert cooldowns and per-person email
limits stop repeats. Locked (expired) workspaces are skipped.
"""
from datetime import timedelta

from django.core.management.base import BaseCommand
from django.utils import timezone

from apps.billing.entitlements import workspace_locked
from apps.notifications.alerts import process_org
from apps.organizations.models import Organization
from apps.traffic.models import TrafficEvent


class Command(BaseCommand):
    help = "Detect traffic spikes and alert workspaces."

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true", help="Print what would alert; record and send nothing.")
        parser.add_argument("--org", type=int, help="Only this organization id.")

    def handle(self, *args, dry_run=False, org=None, **opts):
        now = timezone.now()
        active = (TrafficEvent.objects.filter(created_at__gte=now - timedelta(hours=1))
                  .values_list("website__organization_id", flat=True).distinct())
        orgs = Organization.objects.filter(pk__in=list(active))
        if org:
            orgs = orgs.filter(pk=org)
        alerts = emails = 0
        for o in orgs:
            if workspace_locked(o.id):
                continue
            new, sent = process_org(o, now, dry_run=dry_run)
            for a in new:
                title = a["title"] if isinstance(a, dict) else a.title
                msg = a["message"] if isinstance(a, dict) else a.message
                self.stdout.write(f"{'would alert' if dry_run else 'alert'}: {o.name}: {title} - {msg}")
            alerts += len(new)
            emails += sent
        self.stdout.write(self.style.SUCCESS(f"{alerts} alert(s), {emails} email(s)"))
