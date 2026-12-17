from django.db import migrations


def set_legacy_default(apps, schema_editor):
    connection = schema_editor.connection
    if connection.vendor != "postgresql":
        return

    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT is_nullable, column_default FROM information_schema.columns "
            "WHERE table_schema = current_schema() AND table_name = %s AND column_name = %s",
            ["sales_sale", "price_tier"],
        )
        column = cursor.fetchone()
    if column == ("NO", None):
        quote_name = connection.ops.quote_name
        schema_editor.execute(
            f"ALTER TABLE {quote_name('sales_sale')} "
            f"ALTER COLUMN {quote_name('price_tier')} SET DEFAULT 'RETAIL'"
        )


class Migration(migrations.Migration):

    dependencies = [
        ("sales", "0013_alter_mpesatransaction_status_alter_refund_reason"),
    ]

    operations = [
        migrations.RunPython(set_legacy_default, migrations.RunPython.noop),
    ]
