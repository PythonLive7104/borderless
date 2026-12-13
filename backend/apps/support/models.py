"""Inbound messages from the public contact form.

Stored before anything else happens. The notification email to the team is a
convenience; the row is the record, so a mail outage can never lose an enquiry
from someone the site just promised a reply within one business day.
"""
from django.db import models


class ContactMessage(models.Model):
    name = models.CharField(max_length=120)
    email = models.EmailField()
    company = models.CharField(max_length=160, blank=True)
    message = models.TextField()
    ip = models.GenericIPAddressField(null=True, blank=True)
    handled = models.BooleanField(default=False, help_text="Tick once someone has replied.")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-created_at",)

    def __str__(self):
        return f"{self.email} — {self.created_at:%Y-%m-%d}"


class Feedback(models.Model):
    """Product feedback from signed-in users, sent from the dashboard widget.

    Separate from ContactMessage on purpose: that is a request for help that
    promises a reply; this is a note about the product that does not. Keeping
    them apart stops feedback from drowning real support requests.
    """

    class Category(models.TextChoices):
        USEFULNESS = "usefulness", "How useful it is"
        ACCURACY = "accuracy", "Detection accuracy"
        FALSE_POSITIVE = "false_positive", "Real visitors flagged"
        MISSING = "missing_feature", "Something missing"
        INTEGRATION = "integration", "Trouble connecting or installing"
        OTHER = "other", "Something else"

    user = models.ForeignKey("accounts.User", on_delete=models.SET_NULL, null=True, blank=True,
                             related_name="feedback")
    organization = models.ForeignKey("organizations.Organization", on_delete=models.SET_NULL,
                                     null=True, blank=True, related_name="feedback")
    category = models.CharField(max_length=20, choices=Category.choices, default=Category.OTHER,
                                db_index=True)
    # Overall satisfaction, 1 (poor) to 5 (great). Optional.
    rating = models.PositiveSmallIntegerField(null=True, blank=True)
    message = models.TextField(blank=True, default="")
    # Path only (no query string, which can carry tokens), so we know which page
    # the comment was about.
    page = models.CharField(max_length=200, blank=True, default="")
    handled = models.BooleanField(default=False, help_text="Tick once someone has read and acted on it.")
    admin_note = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-created_at",)
        verbose_name_plural = "feedback"

    def __str__(self):
        return f"{self.get_category_display()} ({self.rating or '-'}) {self.created_at:%Y-%m-%d}"
