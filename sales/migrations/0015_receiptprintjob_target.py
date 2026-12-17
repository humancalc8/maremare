from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("sales", "0014_legacy_price_tier_default"),
    ]

    operations = [
        migrations.AddField(
            model_name="receiptprintjob",
            name="target",
            field=models.CharField(
                choices=[("SERVER", "Server printer"), ("LOCAL_AGENT", "Till printer agent")],
                db_index=True,
                default="SERVER",
                max_length=12,
            ),
        ),
    ]
