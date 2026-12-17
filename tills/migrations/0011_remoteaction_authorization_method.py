from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("tills", "0010_remoteactionapprovalrequest")]

    operations = [
        migrations.AddField(
            model_name="remoteactionapprovalrequest",
            name="authorization_method",
            field=models.CharField(default="EMAIL", max_length=10),
        ),
    ]
