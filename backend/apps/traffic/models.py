from django.db import models
from apps.websites.models import Website


class Visitor(models.Model):
    website = models.ForeignKey(Website, on_delete=models.CASCADE, related_name="visitors")
    visitor_id = models.CharField(max_length=64, db_index=True)  # from browser cookie/storage
    first_seen = models.DateTimeField(auto_now_add=True)
    last_seen = models.DateTimeField(auto_now=True)
    # latest observed signals (denormalized for quick display)
    ip = models.GenericIPAddressField(null=True, blank=True)
    country = models.CharField(max_length=2, blank=True)
    device = models.CharField(max_length=16, blank=True)
    browser = models.CharField(max_length=40, blank=True)
    os = models.CharField(max_length=40, blank=True)
    fingerprint = models.CharField(max_length=16, blank=True)

    class Meta:
        unique_together = ("website", "visitor_id")
        indexes = [models.Index(fields=["website", "last_seen"])]


class Session(models.Model):
    website = models.ForeignKey(Website, on_delete=models.CASCADE, related_name="sessions")
    visitor = models.ForeignKey(Visitor, on_delete=models.CASCADE, related_name="sessions")
    session_id = models.CharField(max_length=64, db_index=True)
    started_at = models.DateTimeField(auto_now_add=True)
    last_seen = models.DateTimeField(auto_now=True)
    landing_url = models.TextField(blank=True)
    referrer = models.TextField(blank=True)
    utm_source = models.CharField(max_length=120, blank=True)
    utm_medium = models.CharField(max_length=120, blank=True)
    utm_campaign = models.CharField(max_length=120, blank=True)
    # Whether this session began with a paid ad click, and on which network.
    # Set once at session creation from the landing URL — see paid_click.py.
    # This is the billing meter customers actually compare against rivals, so
    # it lives on the session rather than the event: one ad click is one
    # session, however many pages the visitor then reads.
    is_paid_click = models.BooleanField(default=False, db_index=True)
    ad_platform = models.CharField(max_length=24, blank=True)
    # The ad platform's OWN campaign id, read from the landing URL (ValueTrack
    # `{campaignid}` via our final-URL suffix). Not utm_campaign, which is a
    # name the advertiser typed: an IP exclusion is a CampaignCriterion and has
    # to be addressed to a campaign by id, so without this there is nothing to
    # push an exclusion to. Indexed because the exclusion allocator groups by it.
    ad_campaign_id = models.CharField(max_length=40, blank=True, db_index=True)
    # The click id, kept as the fallback route to a campaign for accounts that
    # never added the suffix — it can be resolved through the platform API once
    # a developer token exists.
    ad_click_id = models.CharField(max_length=40, blank=True)

    class Meta:
        unique_together = ("website", "session_id")


class TrafficEvent(models.Model):
    class Type(models.TextChoices):
        PAGEVIEW = "pageview", "Pageview"
        EVENT = "event", "Custom event"
        CONVERSION = "conversion", "Conversion"

    website = models.ForeignKey(Website, on_delete=models.CASCADE, related_name="events")
    visitor = models.ForeignKey(Visitor, on_delete=models.CASCADE, related_name="events")
    session = models.ForeignKey(Session, on_delete=models.CASCADE, related_name="events")
    type = models.CharField(max_length=12, choices=Type.choices, default=Type.PAGEVIEW)
    url = models.TextField(blank=True)
    referrer = models.TextField(blank=True)
    event_name = models.CharField(max_length=80, blank=True)

    # server-side signals
    ip = models.GenericIPAddressField(null=True, blank=True)
    country = models.CharField(max_length=2, blank=True)
    device = models.CharField(max_length=16, blank=True)
    browser = models.CharField(max_length=40, blank=True)
    os = models.CharField(max_length=40, blank=True)
    user_agent = models.TextField(blank=True)
    is_headless = models.BooleanField(default=False)

    # risk fields (Phase 6)
    risk_score = models.IntegerField(null=True, blank=True)
    classification = models.CharField(max_length=16, blank=True)  # human/suspicious/bot/fraud
    confidence = models.FloatField(null=True, blank=True)
    signals = models.JSONField(default=list, blank=True)  # contributing risk signals
    action = models.CharField(max_length=8, default="allow")  # allow/review/block/tag
    tag = models.CharField(max_length=60, blank=True)
    # Set only on a monitor-only website: the block/redirect the rules would have
    # applied. `action` is "allow" in that case, because the visitor got through.
    would_action = models.CharField(max_length=8, blank=True, default="")
    fingerprint = models.CharField(max_length=16, blank=True)
    fp_signals = models.JSONField(default=list, blank=True)  # client-side fingerprint flags
    ja3 = models.CharField(max_length=64, blank=True)  # TLS/JA3 fingerprint hash
    ja4 = models.CharField(max_length=64, blank=True)  # TLS/JA4 fingerprint hash
    # Passive behaviour from the JS tracker: mouse/scroll/keys, pointer type,
    # time-to-first-interaction, and the synthetic/human verdicts. Kept as the
    # raw record so a later model can be trained on it without re-instrumenting;
    # empty on the pageview, which carries no behaviour. See the decision engine.
    behaviour = models.JSONField(default=dict, blank=True)
    # A verified ad-network review crawler (labeled, never served a different
    # page). Reported so advertisers can separate real clicks from platform
    # review visits. reviewer_platform names which network (e.g. google_ads).
    is_reviewer = models.BooleanField(default=False)
    reviewer_platform = models.CharField(max_length=32, blank=True)

    created_at = models.DateTimeField(db_index=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["website", "created_at"])]


class Conversion(models.Model):
    website = models.ForeignKey(Website, on_delete=models.CASCADE, related_name="conversions")
    visitor = models.ForeignKey(Visitor, on_delete=models.CASCADE, related_name="conversions")
    session = models.ForeignKey(Session, on_delete=models.SET_NULL, null=True, blank=True, related_name="conversions")
    event_name = models.CharField(max_length=80, default="conversion")
    revenue = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    currency = models.CharField(max_length=8, default="USD")
    utm_source = models.CharField(max_length=120, blank=True)
    utm_campaign = models.CharField(max_length=120, blank=True)
    created_at = models.DateTimeField(db_index=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["website", "created_at"])]


class FalsePositiveReport(models.Model):
    """A customer saying "this visit was a real person".

    Feedback only: filing one changes no score, rule or block, so it can't be
    used to switch protection off. It is kept with a snapshot of the event's
    score and signals (the event row can age out) so reports can be reviewed
    for patterns, e.g. one signal that keeps flagging real people.
    """
    event = models.ForeignKey(TrafficEvent, on_delete=models.SET_NULL, null=True, blank=True,
                              related_name="false_positive_reports")
    website = models.ForeignKey(Website, on_delete=models.CASCADE, related_name="false_positive_reports")
    user = models.ForeignKey("accounts.User", on_delete=models.SET_NULL, null=True, blank=True,
                             related_name="+")
    ip = models.GenericIPAddressField(null=True, blank=True)
    risk_score = models.IntegerField(null=True, blank=True)
    classification = models.CharField(max_length=16, blank=True)
    action = models.CharField(max_length=16, blank=True)
    signals = models.JSONField(default=list, blank=True)
    note = models.CharField(max_length=500, blank=True)
    reviewed = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [models.UniqueConstraint(
            fields=["event", "user"], name="one_false_positive_report_per_user_event")]
