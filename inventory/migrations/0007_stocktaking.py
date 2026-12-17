# Generated for controlled physical stocktaking.
import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("catalog", "0001_initial"),
        ("inventory", "0006_stocklot_receivingitem_expiry_date"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="StocktakeSession",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("name", models.CharField(max_length=120)),
                ("status", models.CharField(choices=[("DRAFT", "Draft"), ("COUNTING", "Counting"), ("REVIEW", "Awaiting approval"), ("APPROVED", "Approved"), ("CANCELLED", "Cancelled")], db_index=True, default="COUNTING", max_length=12)),
                ("started_at", models.DateTimeField()),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("approved_at", models.DateTimeField(blank=True, null=True)),
                ("notes", models.CharField(blank=True, max_length=250)),
                ("approved_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="stocktakes_approved", to=settings.AUTH_USER_MODEL)),
                ("category", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, to="catalog.category")),
                ("created_by", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="stocktakes_created", to=settings.AUTH_USER_MODEL)),
            ],
            options={"ordering": ["-created_at", "-id"]},
        ),
        migrations.CreateModel(
            name="StocktakeCount",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("snapshot_qty", models.IntegerField()),
                ("expected_at_count", models.IntegerField(blank=True, null=True)),
                ("counted_qty", models.PositiveIntegerField(blank=True, null=True)),
                ("counted_at", models.DateTimeField(blank=True, null=True)),
                ("photo", models.ImageField(blank=True, upload_to="stocktakes/evidence/")),
                ("ai_estimate", models.PositiveIntegerField(blank=True, null=True)),
                ("ai_confirmed", models.BooleanField(default=False)),
                ("recount_required", models.BooleanField(default=False)),
                ("recount_qty", models.PositiveIntegerField(blank=True, null=True)),
                ("recounted_at", models.DateTimeField(blank=True, null=True)),
                ("variance", models.IntegerField(blank=True, null=True)),
                ("adjustment_movement", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="stocktake_adjustments", to="inventory.stockmovement")),
                ("counted_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="stocktake_counts", to=settings.AUTH_USER_MODEL)),
                ("product", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="stocktake_counts", to="catalog.product")),
                ("recounted_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="stocktake_recounts", to=settings.AUTH_USER_MODEL)),
                ("session", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="counts", to="inventory.stocktakesession")),
            ],
            options={"ordering": ["product__name"]},
        ),
        migrations.AddConstraint(
            model_name="stocktakecount",
            constraint=models.UniqueConstraint(fields=("session", "product"), name="uniq_stocktake_product"),
        ),
    ]
