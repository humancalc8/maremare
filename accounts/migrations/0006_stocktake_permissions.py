from django.db import migrations


def grant_stocktake_permissions(apps, schema_editor):
    Role = apps.get_model("accounts", "Role")
    RolePermission = apps.get_model("accounts", "RolePermission")

    supervisor = Role.objects.filter(name="Supervisor", is_system=True).first()
    if supervisor:
        RolePermission.objects.get_or_create(role=supervisor, code="stocktake.count")
        RolePermission.objects.get_or_create(role=supervisor, code="stocktake.manage")

    cashier = Role.objects.filter(name="Cashier", is_system=True).first()
    if cashier:
        RolePermission.objects.get_or_create(role=cashier, code="stocktake.count")


class Migration(migrations.Migration):

    dependencies = [
        ("accounts", "0005_cashdrawer_open_permission"),
    ]

    operations = [
        migrations.RunPython(grant_stocktake_permissions, migrations.RunPython.noop),
    ]
