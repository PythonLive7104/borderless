import secrets
from django.conf import settings
from django.db import models, transaction
from django.utils.text import slugify


class Role(models.TextChoices):
    OWNER = "owner", "Owner"
    ADMIN = "admin", "Admin"
    ANALYST = "analyst", "Analyst"


def _token() -> str:
    return secrets.token_urlsafe(24)


class Organization(models.Model):
    name = models.CharField(max_length=120)
    slug = models.SlugField(max_length=140, unique=True)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                              related_name="owned_organizations")
    # Deprecated compatibility field; scan findings now require a verified
    # destination-domain fresh recheck and are not bypassed by this setting.
    link_scan_optout = models.BooleanField(default=False)
    # The workspace's average cost per ad click, in USD. Entered by the customer
    # (or, later, read from a connected Google Ads account). It's the one number
    # the savings estimate needs that we cannot measure ourselves — a click's
    # price lives in the ad platform, not in our traffic. Null until set, so the
    # dashboard shows the count of invalid paid clicks and asks for the CPC
    # rather than inventing a dollar figure.
    avg_cpc = models.DecimalField(max_digits=8, decimal_places=2, null=True, blank=True)
    # Client-report branding, for agencies sending reports under their own name.
    # Text and one colour only: no logo upload, so there is nothing to store or
    # moderate. Blank brand name means the report carries the workspace name.
    report_brand_name = models.CharField(max_length=80, blank=True, default="")
    report_accent = models.CharField(max_length=7, blank=True, default="")
    report_note = models.CharField(max_length=300, blank=True, default="")
    report_hide_attribution = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at"]

    def save(self, *args, **kwargs):
        if not self.slug:
            base = slugify(self.name) or "workspace"
            slug, i = base, 1
            while Organization.objects.filter(slug=slug).exclude(pk=self.pk).exists():
                i += 1
                slug = f"{base}-{i}"
            self.slug = slug
        super().save(*args, **kwargs)

    def __str__(self):
        return self.name


class OrganizationMember(models.Model):
    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name="members")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="memberships")
    role = models.CharField(max_length=10, choices=Role.choices, default=Role.ANALYST)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ("organization", "user")
        ordering = ["created_at"]

    @property
    def can_manage(self) -> bool:
        return self.role in (Role.OWNER, Role.ADMIN)

    def __str__(self):
        return f"{self.user} @ {self.organization} ({self.role})"


class Invitation(models.Model):
    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name="invitations")
    email = models.EmailField()
    role = models.CharField(max_length=10, choices=Role.choices, default=Role.ANALYST)
    token = models.CharField(max_length=48, unique=True, default=_token, db_index=True)
    invited_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True)
    created_at = models.DateTimeField(auto_now_add=True)
    accepted_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    @property
    def pending(self) -> bool:
        return self.accepted_at is None


def create_workspace(user, name: str) -> Organization:
    """Create an organization and add the user as its owner. Atomic, so we can
    never end up with an org whose owner has no membership row — the drift that
    locked owners out of their own workspace with "not a member"."""
    with transaction.atomic():
        org = Organization.objects.create(name=name, owner=user)
        OrganizationMember.objects.create(organization=org, user=user, role=Role.OWNER)
    return org


def ensure_membership(user, org):
    """Return the user's membership for org, self-healing the owner's row if it
    drifted missing. Returns None for a genuine non-member."""
    m = OrganizationMember.objects.filter(organization=org, user=user).first()
    if m:
        return m
    if org.owner_id == user.id:
        m, _ = OrganizationMember.objects.get_or_create(
            organization=org, user=user, defaults={"role": Role.OWNER})
        return m
    return None
