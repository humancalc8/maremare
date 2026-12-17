from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("inventory", "0005_remove_stockmovement_movement_volume_needs_bottle_and_more"),
    ]

    operations = [
        migrations.AddField(
            model_name="stocklot",
            name="expiry_date",
            field=models.DateField(blank=True, db_index=True, help_text="Expiry date printed on this received batch, when available.", null=True),
        ),
        migrations.AddField(
            model_name="receivingitem",
            name="expiry_date",
            field=models.DateField(blank=True, help_text="Expiry date printed on this batch, if supplied by the manufacturer.", null=True),
        ),
    ]
