from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("core", "0018_alter_shopsettings_remote_approval_email")]

    operations = [
        migrations.AddField(
            model_name="shopsettings", name="dashboard_primary",
            field=models.CharField(default="#003B3B", max_length=7),
        ),
        migrations.AddField(
            model_name="shopsettings", name="dashboard_accent",
            field=models.CharField(default="#A6E52B", max_length=7),
        ),
        migrations.AddField(
            model_name="shopsettings", name="dashboard_sidebar",
            field=models.CharField(default="#003333", max_length=7),
        ),
        migrations.AddField(
            model_name="shopsettings", name="dashboard_surface",
            field=models.CharField(default="#FFFFFF", max_length=7),
        ),
    ]
