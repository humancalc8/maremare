from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("core", "0019_shopsettings_dashboard_palette")]

    operations = [
        migrations.AddField(
            model_name="shopsettings",
            name="dashboard_background",
            field=models.CharField(default="#F4F7F7", max_length=7),
        ),
        migrations.AddField(
            model_name="shopsettings",
            name="dashboard_button",
            field=models.CharField(default="#003B3B", max_length=7),
        ),
    ]
