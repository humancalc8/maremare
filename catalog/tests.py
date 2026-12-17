from decimal import Decimal
from unittest.mock import patch

from django.test import TestCase

from accounts.tests import BaseCase
from catalog import services
from catalog.models import Packaging, Product, ProductCode, Shelf, ShelfTransfer
from core.models import AuditLog


def make_product(name="Johnnie Walker Black 750ml", sku="JW-BLK", price="3500", cost="2400", **extra):
    p = Product.objects.create(name=name, sku=sku, selling_price=Decimal(price), buying_cost=Decimal(cost), **extra)
    ProductCode.objects.create(product=p, code=p.sku, kind=ProductCode.KIND_SKU)
    return p


class CatalogCase(BaseCase):
    def setUp(self):
        super().setUp()
        self.product = make_product()


class CodeTests(CatalogCase):
    def test_duplicate_codes_refused_across_products(self):
        other = make_product("Other", "OTH-1")
        services.add_code(self.product, "6001234567890", self.manager)
        with self.assertRaises(services.CatalogError):
            services.add_code(other, "6001234567890", self.manager)
        with self.assertRaises(services.CatalogError):   # SKUs share the same namespace
            services.add_code(other, "jw-blk", self.manager)

    def test_codes_are_case_and_space_insensitive(self):
        services.add_code(self.product, " abc-123 ", self.manager)
        self.assertEqual(services.find_by_code("ABC-123").product, self.product)
        self.assertEqual(services.find_by_code("abc-123 ").product, self.product)

    def test_internal_code_is_generated_unique_and_scannable(self):
        a = services.generate_internal_code(self.product, self.manager)
        b = services.generate_internal_code(self.product, self.manager)
        self.assertNotEqual(a.code, b.code)
        self.assertTrue(a.code.startswith("20") and len(a.code) == 13)
        self.assertEqual(services.find_by_code(a.code).product, self.product)

    def test_pack_barcode_resolves_to_pack(self):
        pack = Packaging.objects.create(product=self.product, name="Carton", units_per_pack=12)
        services.add_code(self.product, "CARTON-JW", self.manager, packaging=pack)
        hit = services.find_by_code("CARTON-JW")
        self.assertEqual(hit.packaging, pack)
        self.assertEqual(hit.units, 12)

    def test_inactive_products_are_not_found(self):
        self.product.active = False
        self.product.save()
        self.assertIsNone(services.find_by_code("JW-BLK"))

    def test_cashier_cannot_add_codes(self):
        with self.assertRaises(services.CatalogError):
            services.add_code(self.product, "NEWCODE1", self.cashier)

    def test_lookup_api_for_cashier(self):
        self.client.force_login(self.cashier)
        r = self.client.get("/api/catalog/lookup/", {"code": "jw-blk"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["item"]["name"], self.product.name)
        self.assertEqual(self.client.get("/api/catalog/lookup/", {"code": "nope"}).status_code, 404)

    def test_product_search_returns_a_scannable_code(self):
        ProductCode.objects.create(product=self.product, code="6001234567890", kind=ProductCode.KIND_BARCODE)
        self.client.force_login(self.cashier)
        r = self.client.get("/api/catalog/search/", {"q": "Johnnie"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["items"][0]["code"], "6001234567890")

    def test_product_search_matches_a_single_character(self):
        self.client.force_login(self.cashier)
        response = self.client.get("/api/catalog/search/", {"q": "J"})
        self.assertEqual(response.status_code, 200)
        item = response.json()["items"][0]
        self.assertEqual(item["product_id"], self.product.pk)
        self.assertIn("image", item)

    def test_receiving_search_includes_inactive_products_but_requires_receiving_permission(self):
        self.product.active = False
        self.product.save(update_fields=["active"])
        self.client.force_login(self.clerk)

        response = self.client.get("/api/catalog/search/", {"q": "Johnnie", "receiving": "1"})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["items"][0]["product_id"], self.product.pk)
        self.assertEqual(response.json()["items"][0]["stock"], 0)
        self.client.force_login(self.cashier)
        self.assertEqual(self.client.get("/api/catalog/search/", {"q": "Johnnie", "receiving": "1"}).status_code, 403)

    def test_product_browse_is_paginated_without_a_search_query(self):
        for i in range(21):
            make_product(f"Browse {i:02}", f"BROWSE-{i:02}")
        self.client.force_login(self.cashier)

        first = self.client.get("/api/catalog/search/", {"browse": "1"}).json()
        second = self.client.get("/api/catalog/search/", {"browse": "1", "offset": first["next_offset"]}).json()

        self.assertEqual(len(first["items"]), 20)
        self.assertTrue(first["has_more"])
        self.assertEqual(first["items"][0]["name"], "Browse 00")
        self.assertEqual(len(second["items"]), 2)
        self.assertFalse(second["has_more"])
        self.assertEqual(second["items"][-1]["name"], self.product.name)
        self.assertEqual(self.client.get("/api/catalog/search/").json()["items"], [])

    def test_lookup_requires_login(self):
        self.assertEqual(self.client.get("/api/catalog/lookup/", {"code": "JW-BLK"}).status_code, 401)


class ImportedProductAttentionTests(CatalogCase):
    def test_dashboard_links_to_scanned_inactive_products_without_other_inactive_items(self):
        from inventory import services as receiving_services

        imported = make_product("Scanned unknown wine", "SCAN-1", active=False,
                                description="Imported from Open Food Facts. Verify details.")
        make_product("Manually deactivated", "OLD-1", active=False, description="Discontinued.")
        receiving = receiving_services.new_receiving(self.manager)
        receiving_services.add_receiving_item(
            receiving, self.manager, product=imported, packaging=None,
            qty_good=1, qty_damaged=0, qty_missing=0, cost_per_pack=Decimal("2400"))
        receiving_services.submit_receiving(receiving.pk, self.manager)
        self.client.force_login(self.manager)

        home = self.client.get("/manage/")
        self.assertContains(home, "1 newly received product")
        self.assertContains(home, 'href="/manage/products/?imported=1&amp;received=1"')
        products = self.client.get("/manage/products/?imported=1")
        self.assertContains(products, imported.name)
        self.assertNotContains(products, "Manually deactivated")
        self.assertContains(products, "set a selling price and stock, then activate")


class PackagingTests(CatalogCase):
    def test_pack_price_defaults_to_unit_times_units(self):
        pack = Packaging.objects.create(product=self.product, name="Carton", units_per_pack=12)
        self.assertEqual(pack.price, Decimal("42000.00"))
        pack.selling_price = Decimal("40000")
        self.assertEqual(pack.price, Decimal("40000.00"))

    def test_each_product_has_its_own_conversion(self):
        beer = make_product("Tusker 500ml", "TUSK", price="250", cost="160", base_unit="bottle")
        Packaging.objects.create(product=self.product, name="Carton", units_per_pack=12)
        Packaging.objects.create(product=beer, name="Crate", units_per_pack=24)
        self.assertEqual(self.product.packagings.get().units_per_pack, 12)
        self.assertEqual(beer.packagings.get().units_per_pack, 24)


class ProductPermissionTests(CatalogCase):
    def product_form(self, **extra):
        from catalog.forms import ProductForm

        data = {"name": self.product.name, "sku": self.product.sku, "base_unit": "bottle",
                "buying_cost": "2400", "selling_price": "3500", "reorder_level": 0, "active": "on"}
        data.update(extra)
        return ProductForm(data, instance=self.product, user=self.manager)

    def test_product_detail_and_related_product_pages_use_responsive_sections(self):
        self.client.force_login(self.manager)
        pages = (
            (f"/manage/products/{self.product.pk}/", "Product details"),
            (f"/manage/products/{self.product.pk}/selling-units/", "Available selling units"),
            (f"/manage/stock/{self.product.pk}/", "Stock movements"),
            (f"/manage/stock/{self.product.pk}/bottles/", "Bottle inventory"),
        )

        for path, heading in pages:
            with self.subTest(path=path):
                response = self.client.get(path)

                self.assertEqual(response.status_code, 200)
                self.assertContains(response, 'class="catalog-detail-page"')
                self.assertContains(response, heading)

    def test_manager_can_delete_product_from_table_view(self):
        self.client.force_login(self.manager)
        response = self.client.get("/manage/products/")
        self.assertContains(response, "Delete")
        self.assertContains(response, f"/manage/products/{self.product.pk}/delete/")

        deleted = self.client.post(f"/manage/products/{self.product.pk}/delete/")
        self.assertEqual(deleted.status_code, 302)
        self.product.refresh_from_db()
        self.assertFalse(self.product.active)
        self.assertTrue(AuditLog.objects.filter(action="product.deactivated", object_ref=str(self.product.pk)).exists())

    def test_cashier_cannot_delete_product(self):
        self.client.force_login(self.cashier)
        response = self.client.post(f"/manage/products/{self.product.pk}/delete/")
        self.assertEqual(response.status_code, 403)
        self.product.refresh_from_db()
        self.assertTrue(self.product.active)

    def test_cashier_and_clerk_cannot_open_product_creation(self):
        for user in (self.cashier, self.clerk):
            self.client.force_login(user)
            self.assertEqual(self.client.get("/manage/products/new/").status_code, 403)

    def test_cashier_sees_products_but_not_costs(self):
        self.client.force_login(self.cashier)
        r = self.client.get("/manage/products/")
        self.assertEqual(r.status_code, 200)
        self.assertNotContains(r, "Avg cost")
        self.assertFalse(services.can_see_cost(self.cashier))
        self.assertFalse(services.can_see_cost(self.clerk))
        self.assertTrue(services.can_see_cost(self.manager))

    def test_product_list_shows_picture_column_and_missing_photo_state(self):
        self.product.image = "products/example.png"
        self.product.save(update_fields=["image"])
        make_product("Product without a photo", "NO-PHOTO")
        self.client.force_login(self.manager)

        with patch.object(self.product.image.storage, "exists", return_value=True):
            response = self.client.get("/manage/products/")

        self.assertContains(response, "<th>Picture</th>")
        self.assertContains(response, 'class="product-thumbnail"')
        self.assertContains(response, 'alt="Johnnie Walker Black 750ml product photo"')
        self.assertContains(response, 'class="product-no-photo">No photo</span>')

    def test_product_form_has_no_colored_heading_underline_or_card_top_border(self):
        self.client.force_login(self.manager)
        response = self.client.get("/manage/products/new/")

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, ".wc h1::after")
        self.assertNotContains(response, "border-top:4px solid #a51e1f")

    def test_product_filters_submit_automatically(self):
        self.client.force_login(self.manager)
        response = self.client.get("/manage/products/")

        self.assertContains(response, 'id="product-filters"')
        self.assertContains(response, 'class="filter-form filter-form--products noprint"')
        self.assertContains(response, 'search.addEventListener("input"')
        self.assertContains(response, 'querySelectorAll("select, input[type=\'checkbox\']")')
        self.assertContains(response, "window.setTimeout(submitFilters, 350)")

    def test_manager_price_change_is_audited_with_old_and_new_value(self):
        from catalog.forms import ProductForm
        form = ProductForm({"name": self.product.name, "sku": self.product.sku, "base_unit": "bottle",
                            "buying_cost": "2400", "selling_price": "3800", "reorder_level": 0, "active": "on"},
                           instance=self.product, user=self.manager)
        self.assertTrue(form.is_valid(), form.errors)
        services.update_product(form, self.manager)
        entry = AuditLog.objects.get(action="product.price_changed")
        self.assertEqual(entry.previous_value["selling_price"], "3500.00")
        self.assertEqual(entry.new_value["selling_price"], "3800.00")
        self.assertEqual(entry.actor, self.manager)

    def test_manager_can_configure_capacity_and_change_is_audited(self):
        form = self.product_form(bottle_capacity_ml="750")
        self.assertTrue(form.is_valid(), form.errors)
        services.update_product(form, self.manager)
        self.product.refresh_from_db()
        self.assertEqual(self.product.bottle_capacity_ml, Decimal("750.00"))
        entry = AuditLog.objects.get(action="product.bottle_capacity_changed")
        self.assertEqual(entry.new_value["bottle_capacity_ml"], "750.00")

    def test_capacity_cannot_be_changed_while_sealed_stock_remains(self):
        form = self.product_form(bottle_capacity_ml="750")
        self.assertTrue(form.is_valid(), form.errors)
        services.update_product(form, self.manager)
        Product.objects.filter(pk=self.product.pk).update(stock_qty=10)

        changed = self.product_form(bottle_capacity_ml="1000")
        self.assertTrue(changed.is_valid(), changed.errors)
        with self.assertRaises(services.CatalogError):
            services.update_product(changed, self.manager)
        self.product.refresh_from_db()
        self.assertEqual(self.product.bottle_capacity_ml, Decimal("750.00"))

    def test_capacity_cannot_be_smaller_than_an_active_selling_unit(self):
        from catalog.models import SellingUnit

        SellingUnit.objects.create(product=self.product, name="Tot", volume_ml=Decimal("30"),
                                   selling_price=Decimal("150"))
        form = self.product_form(bottle_capacity_ml="25")
        self.assertFalse(form.is_valid())
        self.assertIn("bottle_capacity_ml", form.errors)

    def test_capacity_cannot_be_cleared_while_selling_units_are_active(self):
        from catalog.models import SellingUnit

        self.product.bottle_capacity_ml = Decimal("750")
        self.product.save(update_fields=["bottle_capacity_ml"])
        SellingUnit.objects.create(product=self.product, name="Tot", volume_ml=Decimal("30"),
                                   selling_price=Decimal("150"))
        form = self.product_form(bottle_capacity_ml="")
        self.assertFalse(form.is_valid())
        self.assertIn("bottle_capacity_ml", form.errors)

    def test_user_without_price_permission_cannot_even_submit_price(self):
        from accounts.models import Role, RolePermission
        role = Role.objects.create(name="Catalogue editor")
        RolePermission.objects.create(role=role, code="products.manage")
        editor = self.cashier2
        editor.role = role
        editor.save()
        from catalog.forms import ProductForm
        form = ProductForm({"name": "Renamed", "sku": self.product.sku, "base_unit": "bottle", "selling_price": "1",
                            "buying_cost": "1", "reorder_level": 0, "active": "on"}, instance=self.product, user=editor)
        self.assertNotIn("selling_price", form.fields)
        self.assertNotIn("buying_cost", form.fields)
        self.assertTrue(form.is_valid(), form.errors)
        services.update_product(form, editor)
        self.product.refresh_from_db()
        self.assertEqual(self.product.selling_price, Decimal("3500.00"))
        self.assertEqual(self.product.buying_cost, Decimal("2400.0000"))

    def test_stock_quantity_is_not_editable_through_the_form(self):
        from catalog.forms import ProductForm
        self.assertNotIn("stock_qty", ProductForm(user=self.manager).fields)


class BulkProductManagementTests(CatalogCase):
    bulk_url = "/api/catalog/products/bulk/"

    def setUp(self):
        super().setUp()
        self.client.force_login(self.manager)

    def bulk(self, action, products=None, **fields):
        payload = {"action": action, "product_ids": products or [self.product.pk]}
        payload.update(fields)
        return self.post(self.bulk_url, payload)

    def test_quick_price_editor_saves_and_audits_without_product_detail_navigation(self):
        listing = self.client.get("/manage/products/")
        self.assertContains(listing, "Edit selling price")
        self.assertContains(listing, f"/api/catalog/products/{self.product.pk}/price/")

        response = self.post(f"/api/catalog/products/{self.product.pk}/price/",
                             {"selling_price": "3750.25"})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["selling_price"], "3750.25")
        self.product.refresh_from_db()
        self.assertEqual(self.product.selling_price, Decimal("3750.25"))
        audit_entry = AuditLog.objects.get(action="product.price_changed")
        self.assertEqual(audit_entry.previous_value["selling_price"], "3500.00")
        self.assertEqual(audit_entry.new_value["selling_price"], "3750.25")

    def test_quick_price_editor_rejects_price_below_product_minimum(self):
        self.product.min_selling_price = Decimal("3000")
        self.product.save(update_fields=["min_selling_price"])

        response = self.post(f"/api/catalog/products/{self.product.pk}/price/",
                             {"selling_price": "2999.99"})

        self.assertEqual(response.status_code, 400)
        self.product.refresh_from_db()
        self.assertEqual(self.product.selling_price, Decimal("3500.00"))

    def test_bulk_buying_prices_update_selected_products_and_audit_each(self):
        second = make_product("Bulk whisky", "BULK-1")

        response = self.bulk("set_buying_price", [self.product.pk, second.pk], value="2100.1250")

        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()["updated"], 2)
        self.product.refresh_from_db()
        second.refresh_from_db()
        self.assertEqual(self.product.buying_cost, Decimal("2100.1250"))
        self.assertEqual(second.buying_cost, Decimal("2100.1250"))
        self.assertEqual(AuditLog.objects.filter(action="product.cost_changed").count(), 2)

    def test_percentage_margin_uses_buying_cost_and_rounds_to_cents(self):
        second = make_product("Margin whisky", "MARGIN-1", cost="100.01")

        response = self.bulk("percentage_margin", [self.product.pk, second.pk], value="20")

        self.assertEqual(response.status_code, 200, response.content)
        self.product.refresh_from_db()
        second.refresh_from_db()
        self.assertEqual(self.product.selling_price, Decimal("3000.00"))
        self.assertEqual(second.selling_price, Decimal("125.01"))

    def test_margin_rejects_missing_buying_cost_without_partial_updates(self):
        no_cost = make_product("No buying cost", "NO-COST", cost="0")

        response = self.bulk("percentage_margin", [self.product.pk, no_cost.pk], value="25")

        self.assertEqual(response.status_code, 400)
        self.assertIn("No buying cost", response.json()["error"])
        self.product.refresh_from_db()
        self.assertEqual(self.product.selling_price, Decimal("3500.00"))

    def test_fixed_margin_and_fixed_price_adjustment_are_supported(self):
        response = self.bulk("fixed_margin", value="100")
        self.assertEqual(response.status_code, 200, response.content)
        self.product.refresh_from_db()
        self.assertEqual(self.product.selling_price, Decimal("2500.00"))

        response = self.bulk("increase_selling_price", mode="fixed", value="25")
        self.assertEqual(response.status_code, 200, response.content)
        self.product.refresh_from_db()
        self.assertEqual(self.product.selling_price, Decimal("2525.00"))

        response = self.bulk("increase_selling_price", mode="percent", value="10")
        self.assertEqual(response.status_code, 200, response.content)
        self.product.refresh_from_db()
        self.assertEqual(self.product.selling_price, Decimal("2777.50"))

        response = self.bulk("decrease_selling_price", mode="percent", value="10")
        self.assertEqual(response.status_code, 200, response.content)
        self.product.refresh_from_db()
        self.assertEqual(self.product.selling_price, Decimal("2499.75"))

    def test_bulk_selection_controls_render_for_product_managers(self):
        response = self.client.get("/manage/products/")

        self.assertContains(response, 'id="select-all-page"')
        self.assertContains(response, 'data-selection-count')
        self.assertContains(response, 'value="percentage_margin"')
        self.assertContains(response, 'value="stock"')
        self.assertContains(response, 'value="shelf"')
        self.assertContains(response, 'value="delete"')

    def test_bulk_status_and_delete_preserve_product_history(self):
        second = make_product("Second status product", "STATUS-1", active=False)

        response = self.bulk("activate", [self.product.pk, second.pk])
        self.assertEqual(response.status_code, 200, response.content)
        self.product.refresh_from_db()
        second.refresh_from_db()
        self.assertTrue(self.product.active)
        self.assertTrue(second.active)

        response = self.bulk("delete", [self.product.pk, second.pk])
        self.assertEqual(response.status_code, 200, response.content)
        self.product.refresh_from_db()
        second.refresh_from_db()
        self.assertFalse(self.product.active)
        self.assertFalse(second.active)
        self.assertEqual(AuditLog.objects.filter(action="product.deactivated").count(), 2)

    def test_bulk_stock_writes_movements_and_prevents_partial_reduction(self):
        from inventory import services as stock_services
        from inventory.models import StockMovement

        added = self.bulk("stock", mode="add", value=5)
        self.assertEqual(added.status_code, 200, added.content)
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock_qty, 5)
        self.assertEqual(StockMovement.objects.filter(product=self.product).count(), 1)

        reduced = self.bulk("stock", mode="reduce", value=2)
        self.assertEqual(reduced.status_code, 200, reduced.content)
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock_qty, 3)
        self.assertEqual(list(StockMovement.objects.filter(product=self.product).order_by("pk")
                              .values_list("quantity", flat=True)), [5, -2])

        second = make_product("Short stock", "SHORT-1")
        stock_services.adjust_stock(product_id=self.product.pk, movement_type="ADJUST", quantity=5,
                                    user=self.manager, reason="test setup")
        before = StockMovement.objects.filter(product=self.product).count()
        failed = self.bulk("stock", [self.product.pk, second.pk], mode="reduce", value=4)
        self.assertEqual(failed.status_code, 400)
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock_qty, 8)
        self.assertEqual(StockMovement.objects.filter(product=self.product).count(), before)
        self.assertEqual(StockMovement.objects.filter(product=second).count(), 0)

    def test_bulk_stock_set_and_invalid_quantities(self):
        set_stock = self.bulk("stock", mode="set", value=7)
        self.assertEqual(set_stock.status_code, 200, set_stock.content)
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock_qty, 7)

        invalid = self.bulk("stock", mode="add", value=0)
        self.assertEqual(invalid.status_code, 400)
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock_qty, 7)

    def test_bulk_stock_uses_existing_supervisor_approval_per_product(self):
        from accounts.models import Role, RolePermission, User
        from inventory.models import StockMovement

        role = Role.objects.create(name="Bulk stock operator")
        RolePermission.objects.bulk_create([
            RolePermission(role=role, code="products.view"),
            RolePermission(role=role, code="stock.adjust"),
        ])
        operator = User(username="bulk-operator", role=role)
        operator.set_password("Operator-pass-1")
        operator.save()
        second = make_product("Approved stock product", "APPROVED-1")
        self.client.force_login(operator)

        response = self.bulk("stock", [self.product.pk, second.pk], mode="add", value=2,
                             approver_username="boss", approver_secret="Str0ng-pass!")

        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(StockMovement.objects.filter(user=operator).count(), 2)
        self.assertEqual(StockMovement.objects.filter(approved_by=self.manager).count(), 2)
        self.product.refresh_from_db()
        second.refresh_from_db()
        self.assertEqual((self.product.stock_qty, second.stock_qty), (2, 2))

    def test_bulk_shelf_assignment_records_transfer_history(self):
        second = make_product("Shelf whisky", "SHELF-1")
        shelf = Shelf.objects.create(code="B8", name="Back wall")

        response = self.bulk("shelf", [self.product.pk, second.pk], shelf_id=shelf.pk)

        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()["updated"], 2)
        self.product.refresh_from_db()
        second.refresh_from_db()
        self.assertEqual((self.product.shelf_id, second.shelf_id), (shelf.pk, shelf.pk))
        self.assertEqual(ShelfTransfer.objects.count(), 2)

    def test_bulk_operation_rejects_invalid_or_duplicate_product_ids(self):
        duplicate = self.bulk("deactivate", [self.product.pk, self.product.pk])
        missing = self.bulk("deactivate", [self.product.pk, 99999999])

        self.assertEqual(duplicate.status_code, 400)
        self.assertEqual(missing.status_code, 400)
        self.product.refresh_from_db()
        self.assertTrue(self.product.active)

    def test_cashier_cannot_use_bulk_or_quick_price_endpoints(self):
        self.client.force_login(self.cashier)

        bulk = self.bulk("deactivate")
        quick = self.post(f"/api/catalog/products/{self.product.pk}/price/", {"selling_price": "1"})

        self.assertEqual(bulk.status_code, 403)
        self.assertEqual(quick.status_code, 403)
        self.product.refresh_from_db()
        self.assertTrue(self.product.active)
        self.assertEqual(self.product.selling_price, Decimal("3500.00"))


class ShelfTests(CatalogCase):
    def test_moves_are_recorded_and_unchanged_moves_are_ignored(self):
        a, b = Shelf.objects.create(code="a1", name="Whisky"), Shelf.objects.create(code="B2", name="Beer")
        self.assertEqual(a.code, "A1")
        self.assertEqual(services.move_products_to_shelf([self.product], a, self.manager), 1)
        self.assertEqual(services.move_products_to_shelf([self.product], a, self.manager), 0)
        self.assertEqual(services.move_products_to_shelf([self.product], b, self.manager), 1)
        self.product.refresh_from_db()
        self.assertEqual(self.product.shelf, b)
        self.assertEqual(ShelfTransfer.objects.count(), 2)
        t = ShelfTransfer.objects.first()
        self.assertEqual((t.from_shelf, t.to_shelf), (a, b))

    def test_cashier_cannot_move_products(self):
        shelf = Shelf.objects.create(code="C3", name="x")
        with self.assertRaises(services.CatalogError):
            services.move_products_to_shelf([self.product], shelf, self.cashier)

    def test_history_cannot_be_edited_or_deleted(self):
        shelf = Shelf.objects.create(code="D4", name="x")
        services.move_products_to_shelf([self.product], shelf, self.manager)
        t = ShelfTransfer.objects.get()
        with self.assertRaises(PermissionError):
            t.save()
        with self.assertRaises(PermissionError):
            t.delete()


class LabelTests(CatalogCase):
    def test_label_sheet_shows_name_price_code_and_barcode(self):
        services.generate_internal_code(self.product, self.manager)
        self.client.force_login(self.manager)
        r = self.client.get("/manage/labels/print/", {"codes": "JW-BLK", "price": "1", "barcode": "1", "code": "1", "copies": "2"})
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, self.product.name)
        self.assertContains(r, "KES 3500.00")
        self.assertContains(r, "<svg", count=2)
        self.assertEqual(r.content.decode().count('class="label"'), 2)
        self.assertTrue(AuditLog.objects.filter(action="labels.printed").exists())

    def test_a4_labels_preview_on_single_sheets_and_paginate_by_sheet_capacity(self):
        self.client.force_login(self.manager)
        one_page = self.client.get("/manage/labels/print/", {
            "product": self.product.pk, "size": "a4-3x8", "copies": "24", "code": "1",
        })
        self.assertEqual(one_page.status_code, 200)
        self.assertEqual(one_page.content.decode().count('class="sheet a4'), 1)
        self.assertContains(one_page, "A4 print preview")
        self.assertContains(one_page, "@page { size: A4; margin:0; }")
        self.assertContains(one_page, 'onclick="window.print()"')
        self.assertNotContains(one_page, 'window.addEventListener("load"')

        two_pages = self.client.get("/manage/labels/print/", {
            "product": self.product.pk, "size": "a4-3x8", "copies": "25", "code": "1",
        })
        self.assertEqual(two_pages.content.decode().count('class="sheet a4'), 2)
        self.assertContains(two_pages, "2 A4 pages")

    def test_whole_shelf_labels_and_logged_in_cashier_denied(self):
        shelf = Shelf.objects.create(code="E5", name="x")
        services.move_products_to_shelf([self.product], shelf, self.manager)
        self.client.force_login(self.manager)
        r = self.client.get("/manage/labels/print/", {"shelf": shelf.pk, "price": "1", "barcode": "1"})
        self.assertContains(r, self.product.name)
        self.client.force_login(self.cashier)
        self.assertEqual(self.client.get("/manage/labels/print/", {"shelf": shelf.pk}).status_code, 403)

    def test_unauthenticated_users_are_sent_to_login(self):
        r = self.client.get("/manage/products/")
        self.assertEqual(r.status_code, 302)
