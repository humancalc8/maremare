from django.db import migrations, models


def set_unconfigured_shop_name(apps, schema_editor):
    ShopSettings = apps.get_model("core", "ShopSettings")
    # Upgrade only the untouched installation placeholder. Any custom shop name stays intact.
    ShopSettings.objects.filter(pk=1, shop_name="My Wines & Spirits").update(shop_name="Dragon Annex")


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0013_alter_receiptsettings_printer_name"),
    ]

    operations = [
        migrations.AlterField(
            model_name="shopsettings",
            name="shop_name",
            field=models.CharField(default="Dragon Annex", max_length=120),
        ),
        migrations.RunPython(set_unconfigured_shop_name, migrations.RunPython.noop),
    ]
