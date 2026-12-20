from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('billing', '0025_agency_plan'),
    ]

    operations = [
        migrations.AddField(
            model_name='btcpayment',
            name='promo_code',
            field=models.CharField(blank=True, default='', max_length=40),
        ),
    ]
