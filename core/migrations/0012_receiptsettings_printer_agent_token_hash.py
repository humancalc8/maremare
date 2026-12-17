from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0011_repair_receiptsettings_printer_name"),
    ]

    operations = [
        migrations.AddField(
            model_name="receiptsettings",
            name="printer_agent_token_hash",
            field=models.CharField(blank=True, editable=False, max_length=64),
        ),
    ]
