from io import StringIO
from unittest.mock import patch

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import SimpleTestCase

from accounts.tests import BaseCase
from catalog import barcode_list
from catalog.models import Product, ProductCode
from core.models import AuditLog


SEARCH_HTML = """
<html><body>
<table class="randomBarcodes">
<tr><th>Nr</th><th>Barcode</th><th>Product Name</th><th>Measure</th><th>Rating</th></tr>
<tr><td>1</td><td><a>3017620422003</a></td><td>EVER WINES RED</td><td>750ML</td><td>2</td></tr>
<tr><td>2</td><td><a>3017620422003</a></td><td>EVER WINES RED WINE</td><td>750ML</td><td>8</td></tr>
<tr><td>3</td><td><a>4006381333931</a></td><td>EVER WINES WHITE</td><td>ITEM</td><td>1</td></tr>
<tr><td>4</td><td><a>9781843173106</a></td><td>EVER WHITE WINE</td><td>ITEM</td><td>1</td></tr>
</table>
<table><tr><td>9999999999999</td><td>Ignore this unrelated table</td></tr></table>
</body></html>
"""


class BarcodeListParserTests(SimpleTestCase):
    def test_reads_only_rows_from_the_search_results_table(self):
        rows = barcode_list.parse_search_results(SEARCH_HTML)

        self.assertEqual(len(rows), 4)
        self.assertEqual(rows[1], {
            "barcode": "3017620422003", "name": "EVER WINES RED WINE",
            "measure": "750ML", "rating": 8,
        })


class BarcodeListImportTests(BaseCase):
    def setUp(self):
        super().setUp()
        self.fetch = patch("catalog.barcode_list.fetch_search_results", return_value=barcode_list.parse_search_results(SEARCH_HTML))
        self.fetch.start()
        self.addCleanup(self.fetch.stop)

    def run_import(self, *args):
        output = StringIO()
        call_command("import_barcode_list", "--query", "EVER WINES", *args, stdout=output)
        return output.getvalue()

    def test_default_is_preview_only(self):
        output = self.run_import()

        self.assertIn("Preview only", output)
        self.assertEqual(Product.objects.count(), 0)

    def test_apply_creates_inactive_products_and_audits_without_price_or_stock(self):
        output = self.run_import("--apply", "--username", self.manager.username)

        self.assertIn("names containing 'WINES': 3", output)
        self.assertIn("Created 2 inactive product(s)", output)
        product = Product.objects.get(name="EVER WINES RED WINE")
        self.assertFalse(product.active)
        self.assertEqual(product.selling_price, 0)
        self.assertEqual(product.buying_cost, 0)
        self.assertEqual(product.stock_qty, 0)
        self.assertEqual(product.codes.filter(kind=ProductCode.KIND_BARCODE).count(), 1)
        self.assertEqual(product.codes.filter(kind=ProductCode.KIND_SKU).count(), 1)
        self.assertEqual(AuditLog.objects.filter(action="product.imported_external").count(), 2)

    def test_rerun_does_not_duplicate_existing_barcodes(self):
        self.run_import("--apply", "--username", self.manager.username)
        output = self.run_import("--apply", "--username", self.manager.username)

        self.assertIn("Created 0 inactive product(s)", output)
        self.assertEqual(Product.objects.count(), 2)

    def test_upc_result_does_not_duplicate_its_ean13_equivalent(self):
        existing = Product.objects.create(name="Existing UPC product", sku="EXISTING")
        ProductCode.objects.create(product=existing, code="EXISTING", kind=ProductCode.KIND_SKU)
        ProductCode.objects.create(product=existing, code="0036000291452", kind=ProductCode.KIND_BARCODE)
        with patch("catalog.barcode_list.fetch_search_results", return_value=[{
            "barcode": "036000291452", "name": "WINES UPC PRODUCT", "measure": "ITEM", "rating": 1,
        }]):
            output = self.run_import()

        self.assertIn("already in POS or duplicate barcode: 1", output)
        self.assertEqual(Product.objects.count(), 1)

    def test_fetch_images_uses_existing_image_pipeline_for_new_products(self):
        def save_photo(product, image, user):
            product.image = f"products/{product.pk}.jpg"
            return product

        with patch("catalog.management.commands.import_barcode_list.services.fetch_external_product_image",
                   return_value=(object(), "")) as fetch_image, \
                patch("catalog.management.commands.import_barcode_list.services.save_external_product_image",
                      side_effect=save_photo) as save_image:
            output = self.run_import("--apply", "--username", self.manager.username, "--fetch-images")

        self.assertIn("Photos saved: 2/2", output)
        self.assertEqual(fetch_image.call_count, 2)
        self.assertEqual(save_image.call_count, 2)

    def test_fetch_images_also_enriches_an_existing_imported_product_without_photo(self):
        existing = Product.objects.create(
            name="Existing imported wine", sku="IMPORTED",
            description="Imported from Barcode List.", active=False,
        )
        ProductCode.objects.create(product=existing, code="IMPORTED", kind=ProductCode.KIND_SKU)
        ProductCode.objects.create(product=existing, code="3017620422003", kind=ProductCode.KIND_BARCODE)

        def save_photo(product, image, user):
            product.image = f"products/{product.pk}.jpg"
            return product

        with patch("catalog.management.commands.import_barcode_list.services.fetch_external_product_image",
                   return_value=(object(), "")) as fetch_image, \
                patch("catalog.management.commands.import_barcode_list.services.save_external_product_image",
                      side_effect=save_photo):
            output = self.run_import("--apply", "--username", self.manager.username, "--fetch-images")

        self.assertIn("Created 1 inactive product(s)", output)
        self.assertEqual(fetch_image.call_count, 2)
        self.assertEqual(Product.objects.count(), 2)

    def test_fetch_images_requires_apply(self):
        with self.assertRaisesMessage(CommandError, "--fetch-images requires --apply"):
            self.run_import("--fetch-images")

    def test_apply_requires_an_active_product_manager(self):
        with self.assertRaisesMessage(CommandError, "allowed to manage products"):
            self.run_import("--apply", "--username", self.cashier.username)
