"""Agency plan: one subscription covering up to 10 of the owner's workspaces.

Adds Subscription.covered_by and seeds the plan row. Priced $299/month and
$2,990/year; weekly is NOT offered (price 0 means Plan.offers('weekly') is
false). Limits are PER COVERED WORKSPACE and match Basic on monthly billing
(10 sites, 5 redirects per domain, 10,000 ad clicks a month); retention is 90
days instead of 30 so the 30-day client report can compare with the previous
period; the team limit is 10 for agency staff.

No Bachs product ids are seeded: create the monthly and yearly products in the
Bachs dashboard and set them on the plan (admin) or in the env. Until then
checkout answers "isn't available yet" rather than activating for free.
"""
import django.db.models.deletion
from django.db import migrations, models


def seed(apps, schema_editor):
    Plan = apps.get_model("billing", "Plan")
    Plan.objects.update_or_create(slug="agency", defaults=dict(
        name="Agency", price=0, price_monthly=299, price_yearly=2990,
        monthly_events=100000, monthly_ad_clicks=10000, notify_daily_limit=1000,
        retention_days=90, team_members=10, max_campaigns=10,
        max_websites=10, max_websites_monthly=10, max_websites_yearly=10,
        max_redirects=5, max_redirects_monthly=5, max_redirects_yearly=5,
        sort=4))


def unseed(apps, schema_editor):
    apps.get_model("billing", "Plan").objects.filter(slug="agency").delete()


class Migration(migrations.Migration):
    dependencies = [("billing", "0024_payment_record")]
    operations = [
        migrations.AddField(
            model_name="subscription", name="covered_by",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL,
                                    related_name="covers", to="billing.subscription")),
        migrations.RunPython(seed, unseed),
    ]
