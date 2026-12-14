"""Inbound notification channels — an ntfy.sh-style drop for paid workspaces.

A user creates a channel, gets a publish URL with a secret key in it, and pastes
that URL into any form, survey or third-party webhook. Anything that POSTs or
PUTs to the URL lands as a notification in their dashboard feed. No polling, no
outbound config — the key IS the address.

The key is stored only as a hash, shown in full exactly once at creation, and
matched by hash on every publish — same discipline as the REST API keys.
"""
import hashlib
import secrets

from django.db import models

from apps.organizations.models import Organization


def sha256(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


class NotifyChannel(models.Model):
    organization = models.ForeignKey(Organization, on_delete=models.CASCADE,
                                     related_name="notify_channels")
    name = models.CharField(max_length=120)
    prefix = models.CharField(max_length=16)                  # shown in UI, e.g. ntk_1a2b3c4d
    key_hash = models.CharField(max_length=64, db_index=True, unique=True)
    # A paused channel silently drops publishes rather than deleting history, so
    # a leaked key can be shut off without losing what already arrived.
    active = models.BooleanField(default=True)
    last_used = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.name} ({self.prefix})"

    @staticmethod
    def generate():
        """Return (raw_key, prefix, key_hash). The raw key is shown once."""
        raw = "ntk_" + secrets.token_urlsafe(24)
        return raw, raw[:12], sha256(raw)


class Notification(models.Model):
    channel = models.ForeignKey(NotifyChannel, on_delete=models.CASCADE,
                                related_name="notifications")
    title = models.CharField(max_length=200, blank=True)
    message = models.TextField()
    source_ip = models.GenericIPAddressField(null=True, blank=True)
    read = models.BooleanField(default=False, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["channel", "created_at"])]


class NotifyQuota(models.Model):
    """Per-workspace notification usage counters.

    Every workspace is on a daily allowance, so day / day_used is the live
    meter: today's count, reset at local midnight. credits_used is a legacy
    column from an earlier lifetime-pool design, kept to avoid a migration and
    no longer read.
    """
    organization = models.OneToOneField(Organization, on_delete=models.CASCADE,
                                         related_name="notify_quota")
    credits_used = models.BigIntegerField(default=0)
    day = models.DateField(null=True, blank=True)
    day_used = models.BigIntegerField(default=0)
    updated_at = models.DateTimeField(auto_now=True)


class ReportDelivery(models.Model):
    """One weekly report sent to one person for one workspace and week.

    The unique key is what makes the weekly job safe to run twice, or to
    re-run after a crash halfway through the batch: a recipient who already got
    this week's report is skipped, so nobody is emailed twice.
    """
    organization = models.ForeignKey(Organization, on_delete=models.CASCADE,
                                     related_name="report_deliveries")
    user = models.ForeignKey("accounts.User", on_delete=models.CASCADE,
                             related_name="report_deliveries")
    period_end = models.DateField()
    # "weekly" or "monthly": a monthly report's period_end can equal a weekly
    # one's (a Monday that is also the 1st), so the kind is part of the key.
    kind = models.CharField(max_length=10, default="weekly")
    sent_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ("organization", "user", "period_end", "kind")


class TrafficAlert(models.Model):
    """A detected traffic anomaly for a workspace.

    The row is both the record shown in history and the cooldown: before raising
    an alert we look for the same (organization, kind, key) inside its cooldown,
    so a spike that lasts six hours produces one alert, not twenty-four.
    """
    SPIKE = "suspicious_spike"
    QUALITY = "quality_drop"
    IP = "high_risk_ip"
    KINDS = [(SPIKE, "Suspicious traffic spike"), (QUALITY, "Traffic quality drop"),
             (IP, "High-risk IP activity")]

    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name="traffic_alerts")
    kind = models.CharField(max_length=24, choices=KINDS)
    key = models.CharField(max_length=64, blank=True, default="")   # e.g. the IP, for per-IP cooldowns
    title = models.CharField(max_length=200)
    message = models.TextField()
    details = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["organization", "kind", "key", "created_at"])]


class AlertEmail(models.Model):
    """That an alert email went to a person. Drives the per-person frequency limit."""
    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name="alert_emails")
    user = models.ForeignKey("accounts.User", on_delete=models.CASCADE, related_name="alert_emails")
    sent_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        indexes = [models.Index(fields=["user", "organization", "sent_at"])]
