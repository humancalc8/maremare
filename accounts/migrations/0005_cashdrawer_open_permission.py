from django.db import migrations


def grant_cashdrawer_open(apps, schema_editor):
    Role = apps.get_model("accounts", "Role")
    RolePermission = apps.get_model("accounts", "RolePermission")
    supervisor = Role.objects.filter(name="Supervisor", is_system=True).first()
    if supervisor is not None:
        RolePermission.objects.get_or_create(role=supervisor, code="cashdrawer.open")


class Migration(migrations.Migration):

    dependencies = [
        ("accounts", "0004_unrestricted_selling_approval"),
    ]

    operations = [
        migrations.RunPython(grant_cashdrawer_open, migrations.RunPython.noop),
    ]
