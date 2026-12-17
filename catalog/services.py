"""Catalogue business rules. Views call these; they enforce permissions and write the audit trail."""
import urllib.parse
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from django.conf import settings
from django.db import DatabaseError, IntegrityError, transaction

from core import audit

from . import codes, external_lookup
from .models import Brand, CodeSequence, Product, ProductCode, SellingUnit, Shelf, ShelfTransfer


class CatalogError(Exception):
    """A rule was broken; the message is safe to show the user."""


PRICE_FIELDS = ("selling_price", "wholesale_price", "min_selling_price")
COST_FIELDS = ("buying_cost",)


def can_see_cost(user):
    """Buying costs and profit figures are not for cashiers or receiving clerks."""
    return user.can("products.change_cost") or user.can("reports.financial.view")


def _snapshot(product, fields):
    return {f: (str(getattr(product, f)) if getattr(product, f) is not None else None) for f in fields}


def next_sku():
    """Generated SKU, e.g. P000123. Used when the manager does not type one."""
    while True:
        sku = f"P{CodeSequence.next('sku'):06d}"
        if not ProductCode.objects.filter(code=sku).exists():
            return sku


@transaction.atomic
def create_product(form, user, ip=None):
    """Save a validated ProductForm as a new product, register its SKU as a scannable code."""
    if not user.can("products.manage"):
        raise CatalogError("You are not allowed to add products.")
    product = form.save(commit=False)
    online_brand = form.cleaned_data.get("online_brand", "").strip()
    if not product.brand_id and online_brand:
        product.brand = Brand.objects.filter(name__iexact=online_brand).first()
        if product.brand is None:
            product.brand, _ = Brand.objects.get_or_create(name=online_brand)
    if not product.sku:
        product.sku = next_sku()
    try:
        product.sku = codes.validate_text(product.sku)
        product.save()
        form.save_m2m()
        ProductCode.objects.create(product=product, code=product.sku, kind=ProductCode.KIND_SKU, created_by=user)
    except codes.CodeError as exc:
        raise CatalogError(str(exc)) from exc
    except IntegrityError as exc:
        raise CatalogError("That product code is already in use.") from exc
    audit.record("product.created", actor=user, object_type="product", object_ref=product.pk,
                 new={"name": product.name, "sku": product.sku,
                      "bottle_capacity_ml": str(product.bottle_capacity_ml) if product.bottle_capacity_ml else None},
                 ip=ip)
    return product


def import_external_product(raw_code, user, ip=None):
    """Look up and safely save an unknown barcode as an inactive product for manager setup."""
    if not (user.can("sales.make") or user.can("stock.receive")):
        raise CatalogError("You are not allowed to import a product from a barcode scan.")

    code = codes.from_scanner(raw_code)
    if not external_lookup.is_supported_gtin(code):
        return None

    candidates = codes.lookup_candidates(code)
    for candidate in candidates:
        existing = ProductCode.objects.select_related("product").filter(code=candidate).first()
        if existing:
            product = _refresh_external_metadata(existing.product, code, user, ip)
            return product, False

    details = external_lookup.lookup_barcode(code)
    if details is None:
        return None

    image_urls = details.get("image_urls")
    warning = details.get("metadata_warning", "")
    image, warning = _download_external_image(image_urls, code, warning)
    try:
        saved_image_name = ""
        image_storage = None
        with transaction.atomic():
            for candidate in candidates:
                existing = ProductCode.objects.select_related("product").filter(code=candidate).first()
                if existing:
                    if image is not None and not existing.product.image:
                        existing.product.image.save(image.name, image, save=False)
                        saved_image_name = existing.product.image.name
                        image_storage = existing.product.image.storage
                        existing.product.save(update_fields=["image"])
                    return existing.product, False

            source = details.get("source") or "Open Food Facts"
            brand = None
            if details["brand"]:
                brand, _ = Brand.objects.get_or_create(name=details["brand"])
            description = f"Imported from {source}. Verify details and set price and stock before activation."
            if warning:
                description += f" Online metadata warning: {warning}"
            product = Product.objects.create(
                name=details["name"],
                brand=brand,
                description=description,
                sku=next_sku(),
                active=False,
                bottle_capacity_ml=details.get("bottle_capacity_ml"),
            )
            if image is not None:
                product.image.save(image.name, image, save=False)
                saved_image_name = product.image.name
                image_storage = product.image.storage
                product.save(update_fields=["image"])
            ProductCode.objects.create(product=product, code=product.sku, kind=ProductCode.KIND_SKU, created_by=user)
            ProductCode.objects.create(product=product, code=code, kind=ProductCode.KIND_BARCODE, created_by=user)
            audit.record(
                "product.imported_external",
                actor=user,
                object_type="product",
                object_ref=product.pk,
                new={"name": product.name, "code": code, "source": source, "active": False,
                     "image_saved": bool(product.image),
                     "bottle_capacity_ml": str(product.bottle_capacity_ml)
                     if product.bottle_capacity_ml is not None else None},
                ip=ip,
            )
    except IntegrityError:
        if saved_image_name and image_storage is not None:
            image_storage.delete(saved_image_name)
        existing = ProductCode.objects.select_related("product").filter(code=code).first()
        if existing:
            return _refresh_external_metadata(existing.product, code, user, ip), False
        raise
    except DatabaseError:
        if saved_image_name and image_storage is not None:
            image_storage.delete(saved_image_name)
        raise
    if warning:
        product._external_metadata_warning = warning
    product._external_lookup_details = details
    return product, True


def _download_external_image(image_urls, code, warning=""):
    if not image_urls:
        return None, warning
    try:
        return external_lookup.download_product_image(image_urls, code), warning
    except external_lookup.ExternalImageError as exc:
        warning = " ".join(part for part in (warning, f"Product image could not be saved: {exc}") if part)
        return None, warning


def enrich_missing_product_image(product, raw_code, user, ip=None):
    """On stock receiving, fill a missing product image from an exact public GTIN match.

    Existing manager-entered product names and selling prices are never changed. The six-hour
    provider cache prevents repeated scans of the same barcode from generating repeated lookups.
    """
    if product.image_url or not external_lookup.is_supported_gtin(raw_code):
        return product, None
    try:
        details = external_lookup.lookup_barcode(raw_code)
    except external_lookup.ExternalLookupError:
        # A local product match remains usable when an online provider is unavailable or rate limited.
        return product, None
    if not details:
        return product, None

    reference_price = None
    if details.get("reference_price") is not None:
        reference_price = {
            "amount": str(details["reference_price"]),
            "currency": details.get("reference_price_currency") or "unknown",
            "source": details.get("source") or "public product database",
        }

    image, _warning = _download_external_image(
        details.get("image_urls"), codes.from_scanner(raw_code), details.get("metadata_warning", ""))
    if image is not None:
        product = save_external_product_image(product, image, user, ip=ip)
    return product, reference_price


def fetch_external_product_image(raw_code):
    details = external_lookup.lookup_barcode(raw_code)
    if details is None:
        return None, "No online product information was found for this barcode."
    return _download_external_image(
        details.get("image_urls"), codes.from_scanner(raw_code), details.get("metadata_warning", ""))


def save_external_product_image(product, image, user, ip=None):
    if image is None or product.image:
        return product

    saved_image_name = ""
    image_storage = product.image.storage
    try:
        with transaction.atomic():
            product = Product.objects.select_for_update().get(pk=product.pk)
            if product.image:
                return product
            product.image.save(image.name, image, save=False)
            saved_image_name = product.image.name
            image_storage = product.image.storage
            product.save(update_fields=["image"])
            audit.record("product.external_image_saved", actor=user, object_type="product", object_ref=product.pk,
                         new={"image_saved": True}, ip=ip)
    except (DatabaseError, OSError):
        if saved_image_name:
            image_storage.delete(saved_image_name)
        raise
    return product


def _refresh_external_metadata(product, code, user, ip):
    """Fill missing fields on an earlier online import without replacing manager-supplied values."""
    imported_inactive = not product.active and product.description.startswith("Imported from ")
    if (not imported_inactive or (product.image and product.bottle_capacity_ml is not None)
            or not settings.OPEN_FOOD_FACTS_ENABLED):
        return product

    details = external_lookup.lookup_barcode(code)
    if details is None:
        return product
    product._external_lookup_details = details
    image_urls = details.get("image_urls")
    warning = details.get("metadata_warning", "")
    image, warning = _download_external_image(image_urls if not product.image else None, code, warning)
    saved_image_name = ""
    image_storage = None
    try:
        with transaction.atomic():
            product = Product.objects.select_for_update().get(pk=product.pk)
            if product.active or not product.description.startswith("Imported from "):
                return product

            changed_fields = []
            if product.bottle_capacity_ml is None and details.get("bottle_capacity_ml") is not None:
                product.bottle_capacity_ml = details["bottle_capacity_ml"]
                changed_fields.append("bottle_capacity_ml")
            if not product.image and image is not None:
                product.image.save(image.name, image, save=False)
                saved_image_name = product.image.name
                image_storage = product.image.storage
                changed_fields.append("image")
            if changed_fields:
                product.save(update_fields=changed_fields)
                audit.record(
                    "product.external_metadata_updated",
                    actor=user,
                    object_type="product",
                    object_ref=product.pk,
                    new={"image_saved": bool(product.image),
                         "bottle_capacity_ml": str(product.bottle_capacity_ml)
                         if product.bottle_capacity_ml is not None else None},
                    ip=ip,
                )
    except DatabaseError:
        if saved_image_name and image_storage is not None:
            image_storage.delete(saved_image_name)
        raise
    if warning:
        product._external_metadata_warning = warning
    return product


def unknown_code_response(user, raw_code):
    """What to tell the till when a code is in no catalogue: the message, and a prefilled add link for managers."""
    code = codes.from_scanner(raw_code)
    online = external_lookup.is_supported_gtin(code)
    error = "Code not found locally or in the online barcode databases." if online else "Code not found."
    info = {"ok": False, "code": code}
    if code and user.can("products.manage"):
        info["add_url"] = "/manage/products/new/?" + urllib.parse.urlencode({"barcode": code})
    elif online:
        error += " Ask a manager to add this product."
    info["error"] = error
    return info


@transaction.atomic
def update_product(form, user, ip=None):
    """Save an edited ProductForm. Price and cost changes are permission-checked and audited."""
    if not user.can("products.manage"):
        raise CatalogError("You are not allowed to edit products.")
    old = Product.objects.get(pk=form.instance.pk)
    before_prices, before_costs = _snapshot(old, PRICE_FIELDS), _snapshot(old, COST_FIELDS)
    before_capacity = old.bottle_capacity_ml
    product = form.save()
    product.refresh_from_db()          # read back the stored (rounded) values for the audit trail
    after_prices, after_costs = _snapshot(product, PRICE_FIELDS), _snapshot(product, COST_FIELDS)
    # Defence in depth: the form already hides these fields from people without the permission.
    if after_prices != before_prices and not user.can("products.change_price"):
        raise CatalogError("You are not allowed to change selling prices.")
    if after_costs != before_costs and not user.can("products.change_cost"):
        raise CatalogError("You are not allowed to change buying costs.")
    if product.bottle_capacity_ml != before_capacity:
        _validate_bottle_capacity_change(old, product)
        audit.record("product.bottle_capacity_changed", actor=user, object_type="product", object_ref=product.pk,
                     previous={"bottle_capacity_ml": str(before_capacity) if before_capacity is not None else None},
                     new={"bottle_capacity_ml": str(product.bottle_capacity_ml)
                          if product.bottle_capacity_ml is not None else None}, ip=ip)
    if after_prices != before_prices:
        audit.record("product.price_changed", actor=user, object_type="product", object_ref=product.pk,
                     previous=before_prices, new=after_prices, ip=ip)
    if after_costs != before_costs:
        audit.record("product.cost_changed", actor=user, object_type="product", object_ref=product.pk,
                     previous=before_costs, new=after_costs, ip=ip)
    if old.active != product.active:
        audit.record("product.activated" if product.active else "product.deactivated", actor=user,
                     object_type="product", object_ref=product.pk, ip=ip)
    audit.record("product.updated", actor=user, object_type="product", object_ref=product.pk, ip=ip,
                 previous={"name": old.name, "shelf": old.shelf_id}, new={"name": product.name, "shelf": product.shelf_id})
    return product


@transaction.atomic
def deactivate_product(product, user, ip=None):
    """Remove a product from normal catalogue use without destroying stock or sales history."""
    if not user.can("products.manage"):
        raise CatalogError("You are not allowed to delete products.")
    product = Product.objects.select_for_update().get(pk=product.pk)
    if product.active:
        product.active = False
        product.save(update_fields=["active"])
        audit.record("product.deactivated", actor=user, object_type="product", object_ref=product.pk,
                     previous={"active": True}, new={"active": False}, ip=ip)
    return product


def _validate_bottle_capacity_change(old, product):
    """Keep the sealed-stock capacity stable while bottles that use the old value remain."""
    from inventory.models import Bottle      # inventory imports catalog, so import lazily

    if old.bottle_capacity_ml is not None and old.stock_qty > 0:
        raise CatalogError("Bottle capacity cannot change while sealed stock remains. Deplete that stock first.")
    opened_capacities = set(Bottle.objects.filter(product=old, status=Bottle.OPENED)
                            .values_list("capacity_ml", flat=True))
    if opened_capacities and (product.bottle_capacity_ml is None or opened_capacities != {product.bottle_capacity_ml}):
        raise CatalogError("Bottle capacity must match every currently opened bottle.")


@transaction.atomic
def add_code(product, raw_code, user, *, kind=ProductCode.KIND_BARCODE, packaging=None, ip=None):
    """Attach a barcode or manual code. Duplicates are refused across the whole shop."""
    if not user.can("products.manage"):
        raise CatalogError("You are not allowed to add product codes.")
    if packaging is not None and packaging.product_id != product.pk:
        raise CatalogError("That pack size belongs to a different product.")
    try:
        code = codes.validate_text(raw_code)
    except codes.CodeError as exc:
        raise CatalogError(str(exc)) from exc
    existing = ProductCode.objects.select_related("product").filter(code=code).first()
    if existing:
        raise CatalogError(f"Code {code} already belongs to '{existing.product.name}'.")
    try:
        with transaction.atomic():
            pc = ProductCode.objects.create(product=product, packaging=packaging, code=code, kind=kind, created_by=user)
    except IntegrityError as exc:
        raise CatalogError(f"Code {code} is already in use.") from exc
    audit.record("product.code_added", actor=user, object_type="product", object_ref=product.pk,
                 new={"code": code, "kind": kind, "packaging": packaging.pk if packaging else None}, ip=ip)
    return pc


@transaction.atomic
def generate_internal_code(product, user, *, packaging=None, ip=None):
    """Create a shop-generated EAN-13 for a product that has no barcode (or needs a pack barcode)."""
    for _ in range(20):
        candidate = codes.internal_ean13(CodeSequence.next("internal"))
        if not ProductCode.objects.filter(code=candidate).exists():
            return add_code(product, candidate, user, kind=ProductCode.KIND_INTERNAL, packaging=packaging, ip=ip)
    raise CatalogError("Could not generate a unique code. Try again.")


def find_by_code(raw_code, *, include_inactive=False):
    """Resolve a scan, excluding inactive products unless the caller explicitly includes them."""
    candidates = codes.lookup_candidates(raw_code)
    if not candidates:
        return None
    hits_query = ProductCode.objects.select_related("product", "packaging").filter(code__in=candidates)
    if not include_inactive:
        hits_query = hits_query.filter(product__active=True)
    hits = {hit.code: hit for hit in hits_query}
    for candidate in candidates:             # the code exactly as scanned always wins over its UPC/EAN twin
        if candidate in hits:
            return hits[candidate]
    return None


def label_code_for(product):
    """The code printed on a label: shop-generated first, then manufacturer barcode, then SKU."""
    order = {ProductCode.KIND_INTERNAL: 0, ProductCode.KIND_BARCODE: 1, ProductCode.KIND_MANUAL: 2, ProductCode.KIND_SKU: 3}
    rows = [c for c in product.codes.all() if c.packaging_id is None]
    rows.sort(key=lambda c: order.get(c.kind, 9))
    return rows[0].code if rows else product.sku


@transaction.atomic
def move_products_to_shelf(products, shelf, user, ip=None):
    """Assign products to a shelf (or None to unassign) and record every move."""
    if not user.can("shelves.manage"):
        raise CatalogError("You are not allowed to move products between shelves.")
    moved = 0
    for product in Product.objects.select_for_update().filter(pk__in=[p.pk for p in products]):
        if product.shelf_id == (shelf.pk if shelf else None):
            continue
        ShelfTransfer.objects.create(product=product, from_shelf=product.shelf, to_shelf=shelf, user=user)
        product.shelf = shelf
        product.save(update_fields=["shelf"])
        audit.record("shelf.product_moved", actor=user, object_type="product", object_ref=product.pk,
                     new={"shelf": shelf.code if shelf else None}, ip=ip)
        moved += 1
    return moved


PRODUCT_IDS_LIMIT = 500
SELLING_PRICE_MAX = Decimal("9999999999.99")
BUYING_COST_MAX = Decimal("99999999.9999")


def clean_product_ids(values):
    """Validate a bounded, unique product ID list received from a bulk operation."""
    if not isinstance(values, list) or not values or len(values) > PRODUCT_IDS_LIMIT:
        raise CatalogError(f"Select between 1 and {PRODUCT_IDS_LIMIT} products.")
    ids = []
    for value in values:
        if isinstance(value, bool) or not isinstance(value, (int, str)):
            raise CatalogError("The selected products are invalid.")
        text = str(value).strip()
        if not text.isascii() or not text.isdecimal() or len(text) > 19:
            raise CatalogError("The selected products are invalid.")
        product_id = int(text)
        if product_id < 1:
            raise CatalogError("The selected products are invalid.")
        ids.append(product_id)
    if len(set(ids)) != len(ids):
        raise CatalogError("A product was selected more than once. Refresh the list and try again.")
    return ids


def _bulk_decimal(value, label, *, places, maximum, allow_zero=True):
    try:
        amount = Decimal(str(value).strip())
        if not amount.is_finite() or amount < 0 or amount > maximum:
            raise InvalidOperation
        quantum = Decimal("1").scaleb(-places)
        rounded = amount.quantize(quantum, rounding=ROUND_HALF_UP)
    except (InvalidOperation, TypeError, ValueError, AttributeError):
        raise CatalogError(f"{label} must be a valid amount.") from None
    if amount != rounded:
        raise CatalogError(f"{label} can have at most {places} decimal places.")
    if not allow_zero and amount == 0:
        raise CatalogError(f"{label} must be greater than zero.")
    return rounded


def _validate_selling_price(product, price):
    if product.min_selling_price is not None and price < product.min_selling_price:
        raise CatalogError(f"The price for '{product.name}' cannot be below its minimum "
                           f"({product.min_selling_price}).")
    if product.wholesale_price is not None and price < product.wholesale_price:
        raise CatalogError(f"The price for '{product.name}' cannot be below its wholesale price "
                           f"({product.wholesale_price}).")


def clean_bulk_stock_input(value, mode):
    if not isinstance(mode, str) or mode not in {"add", "reduce", "set"}:
        raise CatalogError("Choose whether to add, reduce, or set stock.")
    try:
        quantity = int(value)
    except (TypeError, ValueError, OverflowError):
        raise CatalogError("Stock quantity must be a whole number.") from None
    if isinstance(value, bool) or str(value).strip() != str(quantity):
        raise CatalogError("Stock quantity must be a whole number.")
    if quantity < 0 or quantity > 2147483647 or (mode != "set" and quantity == 0):
        raise CatalogError("Enter a valid stock quantity.")
    return quantity


@transaction.atomic
def update_selling_price(product_id, value, user, ip=None):
    """Change one listed selling price without opening the product form."""
    if not user.can("products.manage") or not user.can("products.change_price"):
        raise CatalogError("You are not allowed to change selling prices.")
    price = _bulk_decimal(value, "Selling price", places=2, maximum=SELLING_PRICE_MAX)
    product = Product.objects.select_for_update().get(pk=product_id)
    _validate_selling_price(product, price)
    if product.selling_price == price:
        return product
    previous = {"selling_price": str(product.selling_price)}
    product.selling_price = price
    product.save(update_fields=["selling_price"])
    audit.record("product.price_changed", actor=user, object_type="product", object_ref=product.pk,
                 previous=previous, new={"selling_price": str(product.selling_price)}, ip=ip)
    return product


@transaction.atomic
def bulk_manage_products(product_ids, user, *, action, value=None, mode=None, reason="", shelf_id=None,
                         approval_tokens=None, ip=None):
    """Apply one validated bulk operation atomically, preserving each domain's audit/service rules."""
    if not isinstance(action, str):
        raise CatalogError("Choose a supported bulk action.")
    ids = clean_product_ids(product_ids)
    products = list(Product.objects.select_for_update().filter(pk__in=ids).order_by("pk"))
    if len(products) != len(ids):
        raise CatalogError("One or more selected products no longer exist. Refresh the list and try again.")

    status_actions = {"activate", "deactivate", "delete"}
    buying_actions = {"set_buying_price"}
    selling_actions = {"set_selling_price", "percentage_margin", "fixed_margin",
                       "increase_selling_price", "decrease_selling_price"}
    if action in status_actions:
        if not user.can("products.manage"):
            raise CatalogError("You are not allowed to manage product status.")
    elif action in buying_actions:
        if not user.can("products.manage") or not user.can("products.change_cost"):
            raise CatalogError("You are not allowed to change buying costs.")
    elif action in selling_actions:
        if not user.can("products.manage") or not user.can("products.change_price"):
            raise CatalogError("You are not allowed to change selling prices.")
        if action in {"percentage_margin", "fixed_margin"} and not user.can("products.change_cost"):
            raise CatalogError("You are not allowed to use buying costs to calculate selling prices.")
    elif action == "stock":
        if not user.can("stock.adjust"):
            raise CatalogError("You are not allowed to adjust stock.")
    elif action == "shelf":
        if not user.can("shelves.manage"):
            raise CatalogError("You are not allowed to move products between shelves.")
    else:
        raise CatalogError("Choose a supported bulk action.")

    if action in status_actions:
        active = action == "activate"
        changed = [p for p in products if p.active != active]
        for product in changed:
            product.active = active
        if changed:
            Product.objects.bulk_update(changed, ["active"])
            for product in changed:
                audit.record("product.activated" if active else "product.deactivated", actor=user,
                             object_type="product", object_ref=product.pk,
                             previous={"active": not active}, new={"active": active}, ip=ip)
        return {"updated": len(changed), "products": len(products)}

    if action == "shelf":
        if shelf_id in (None, ""):
            shelf = None
        else:
            if isinstance(shelf_id, bool) or not (
                    isinstance(shelf_id, int)
                    or isinstance(shelf_id, str) and shelf_id.isascii() and shelf_id.isdecimal()):
                raise CatalogError("Choose an active shelf or select Unassigned.")
            try:
                shelf = Shelf.objects.get(pk=int(shelf_id), active=True)
            except (TypeError, ValueError, Shelf.DoesNotExist):
                raise CatalogError("Choose an active shelf or select Unassigned.") from None
        moved = move_products_to_shelf(products, shelf, user, ip=ip)
        return {"updated": moved, "products": len(products)}

    if action == "stock":
        from inventory import services as stock_services

        quantity = clean_bulk_stock_input(value, mode)
        note = str(reason or "").strip()[:250] or f"Bulk stock update ({mode})"
        changed = 0
        for product in products:
            delta = quantity if mode == "add" else -quantity if mode == "reduce" else quantity - product.stock_qty
            if not delta:
                continue
            if product.stock_qty + delta > 2147483647:
                raise CatalogError(f"The resulting stock for '{product.name}' is too large.")
            stock_services.adjust_stock(
                product_id=product.pk, movement_type="ADJUST", quantity=delta, user=user, reason=note,
                approval_token=(approval_tokens or {}).get(product.pk), reference="Bulk stock update", ip=ip)
            changed += 1
        return {"updated": changed, "products": len(products)}

    changes = []
    if action == "set_buying_price":
        amount = _bulk_decimal(value, "Buying price", places=4, maximum=BUYING_COST_MAX)
        for product in products:
            changes.append((product, "buying_cost", amount))
    elif action == "set_selling_price":
        amount = _bulk_decimal(value, "Selling price", places=2, maximum=SELLING_PRICE_MAX)
        for product in products:
            _validate_selling_price(product, amount)
            changes.append((product, "selling_price", amount))
    elif action in {"percentage_margin", "fixed_margin"}:
        if action == "percentage_margin":
            margin = _bulk_decimal(value, "Profit margin", places=2, maximum=Decimal("99.99"),
                                   allow_zero=False)
        else:
            margin = _bulk_decimal(value, "Fixed profit per unit", places=2, maximum=SELLING_PRICE_MAX,
                                   allow_zero=False)
        missing = [p.name for p in products if p.buying_cost <= 0]
        if missing:
            names = ", ".join(missing[:8])
            suffix = f" and {len(missing) - 8} more" if len(missing) > 8 else ""
            raise CatalogError(f"Set a positive buying price first for: {names}{suffix}.")
        for product in products:
            if action == "percentage_margin":
                price = (product.buying_cost * 100 / (100 - margin)).quantize(
                    Decimal("0.01"), rounding=ROUND_HALF_UP)
            else:
                price = (product.buying_cost + margin).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            if price > SELLING_PRICE_MAX:
                raise CatalogError(f"The calculated selling price for '{product.name}' is too large.")
            _validate_selling_price(product, price)
            changes.append((product, "selling_price", price))
    else:
        if not isinstance(mode, str) or mode not in {"percent", "fixed"}:
            raise CatalogError("Choose a percentage or fixed amount adjustment.")
        percent = mode == "percent"
        amount = _bulk_decimal(value, "Price adjustment", places=2,
                               maximum=Decimal("9999999999.99"), allow_zero=False)
        for product in products:
            delta = (product.selling_price * amount / 100 if percent else amount)
            price = product.selling_price + delta if action == "increase_selling_price" else product.selling_price - delta
            price = price.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            if price < 0 or price > SELLING_PRICE_MAX:
                raise CatalogError(f"The adjusted selling price for '{product.name}' is out of range.")
            _validate_selling_price(product, price)
            changes.append((product, "selling_price", price))

    changed = []
    audit_action = "product.cost_changed" if action in buying_actions else "product.price_changed"
    field_name = "buying_cost" if action in buying_actions else "selling_price"
    for product, field, amount in changes:
        if getattr(product, field) == amount:
            continue
        old_value = str(getattr(product, field))
        setattr(product, field, amount)
        changed.append((product, old_value, str(amount)))
    if changed:
        Product.objects.bulk_update([entry[0] for entry in changed], [field_name])
        for product, old_value, new_value in changed:
            audit.record(audit_action, actor=user, object_type="product", object_ref=product.pk,
                         previous={field_name: old_value}, new={field_name: new_value}, ip=ip)
    return {"updated": len(changed), "products": len(products)}


# --- Selling units (measures sold from an open bottle) ----------------------------------------------
#
# Who may do what:
#   create a unit ............ products.manage AND products.change_price (a unit always has a price)
#   rename / change volume ... products.manage
#   change a unit's price .... products.change_price (and products.manage)
#   enable / disable ......... products.manage
#   see the configured units . products.view
# Cashiers hold none of the write permissions. They can only *select* an active unit (sellable_units /
# get_sellable_unit); the price they get is always the stored one.

UNIT_NAME_MAX = 40
UNIT_VOLUME_MAX = Decimal("99999999.99")      # SellingUnit.volume_ml is Decimal(10, 2)
UNIT_PRICE_MAX = Decimal("9999999999.99")     # SellingUnit.selling_price is Decimal(12, 2)
UNIT_FIELDS = ("name", "volume_ml", "selling_price", "active")


def _decimal_2dp(value, what):
    try:
        amount = Decimal(str(value).strip())
        if not amount.is_finite():
            raise InvalidOperation
    except (InvalidOperation, TypeError, ValueError, AttributeError):
        raise CatalogError(f"{what} must be a valid number.") from None
    if amount != amount.quantize(Decimal("0.01")):
        raise CatalogError(f"{what} can have at most two decimal places.")
    return amount.quantize(Decimal("0.01"))


def _clean_unit_name(product, name, exclude_pk=None):
    name = " ".join(str(name or "").split())
    if not name:
        raise CatalogError("The selling unit needs a name.")
    if len(name) > UNIT_NAME_MAX:
        raise CatalogError(f"The name can have at most {UNIT_NAME_MAX} characters.")
    clash = SellingUnit.objects.filter(product=product, name__iexact=name)
    if exclude_pk:
        clash = clash.exclude(pk=exclude_pk)
    if clash.exists():
        raise CatalogError(f"'{product.name}' already has a selling unit called '{name}'.")
    return name


def _largest_known_bottle_ml(product):
    from inventory.models import Bottle      # inventory imports catalog, so import lazily

    return (Bottle.objects.filter(product=product).order_by("-capacity_ml")
            .values_list("capacity_ml", flat=True).first())


def _clean_unit_volume(product, volume, exclude_pk=None, check_active_clash=True):
    volume = _decimal_2dp(volume, "Volume")
    if volume <= 0:
        raise CatalogError("Volume must be greater than zero millilitres.")
    if volume > UNIT_VOLUME_MAX:
        raise CatalogError("That volume is too large.")
    largest = product.bottle_capacity_ml or _largest_known_bottle_ml(product)
    if largest is not None and volume > largest:
        raise CatalogError(f"A selling unit cannot be bigger than the largest bottle on record ({largest} ml).")
    if check_active_clash:
        clash = SellingUnit.objects.filter(product=product, volume_ml=volume, active=True)
        if exclude_pk:
            clash = clash.exclude(pk=exclude_pk)
        other = clash.first()
        if other:
            raise CatalogError(f"'{other.name}' is already an active {volume} ml unit for this product. "
                               "Turn it off first, or pick a different volume.")
    return volume


def _clean_unit_price(price):
    price = _decimal_2dp(price, "Selling price")
    if price <= 0:
        raise CatalogError("The selling price must be greater than zero.")
    if price > UNIT_PRICE_MAX:
        raise CatalogError("That selling price is too large.")
    return price


def _unit_snapshot(unit):
    return {"name": unit.name, "volume_ml": str(unit.volume_ml), "selling_price": str(unit.selling_price),
            "active": unit.active}


def _lock_unit(unit):
    product_id = SellingUnit.objects.values_list("product_id", flat=True).get(pk=unit.pk)
    product = Product.objects.select_for_update().get(pk=product_id)
    locked = SellingUnit.objects.select_for_update().get(pk=unit.pk, product=product)
    locked.product = product
    return locked


@transaction.atomic
def create_selling_unit(product, user, *, name, volume_ml, selling_price, active=True, ip=None):
    """Add a measure (e.g. Tot 30 ml) to a product. Needs products.manage and products.change_price."""
    if not user.can("products.manage"):
        raise CatalogError("You are not allowed to configure selling units.")
    if not user.can("products.change_price"):
        raise CatalogError("You are not allowed to set selling prices.")
    product = Product.objects.select_for_update().get(pk=product.pk)
    if not product.active:
        raise CatalogError("Selling units cannot be added to an inactive product.")
    name = _clean_unit_name(product, name)
    volume = _clean_unit_volume(product, volume_ml, check_active_clash=bool(active))
    price = _clean_unit_price(selling_price)
    try:
        with transaction.atomic():
            unit = SellingUnit.objects.create(product=product, name=name, volume_ml=volume, selling_price=price,
                                              active=bool(active))
    except IntegrityError as exc:
        raise CatalogError("That name or volume is already used by another selling unit.") from exc
    audit.record("selling_unit.created", actor=user, object_type="product", object_ref=product.pk,
                 new={"unit_id": unit.pk, **_unit_snapshot(unit)}, ip=ip)
    return unit


@transaction.atomic
def update_selling_unit(unit, user, *, name=None, volume_ml=None, selling_price=None, ip=None):
    """Edit a unit's name, volume or price. Arguments left as None are not changed.

    Past sales are unaffected: sale lines keep their own snapshot of the name, volume and price.
    """
    if not user.can("products.manage"):
        raise CatalogError("You are not allowed to configure selling units.")
    unit = _lock_unit(unit)
    before = _unit_snapshot(unit)
    if selling_price is not None and _decimal_2dp(selling_price, "Selling price") != unit.selling_price:
        if not user.can("products.change_price"):
            raise CatalogError("You are not allowed to change selling prices.")
        unit.selling_price = _clean_unit_price(selling_price)
    if name is not None:
        unit.name = _clean_unit_name(unit.product, name, exclude_pk=unit.pk)
    if volume_ml is not None and _decimal_2dp(volume_ml, "Volume") != unit.volume_ml:
        unit.volume_ml = _clean_unit_volume(unit.product, volume_ml, exclude_pk=unit.pk,
                                            check_active_clash=unit.active)
    after = _unit_snapshot(unit)
    if after == before:
        return unit
    try:
        with transaction.atomic():
            unit.save(update_fields=["name", "volume_ml", "selling_price"])
    except IntegrityError as exc:
        raise CatalogError("That name or volume is already used by another selling unit.") from exc
    changed = {k for k in UNIT_FIELDS if before[k] != after[k]}
    if changed & {"name", "volume_ml"}:
        audit.record("selling_unit.updated", actor=user, object_type="product", object_ref=unit.product_id,
                     previous={"unit_id": unit.pk, **before}, new={"unit_id": unit.pk, **after}, ip=ip)
    if "selling_price" in changed:
        audit.record("selling_unit.price_changed", actor=user, object_type="product", object_ref=unit.product_id,
                     previous={"unit_id": unit.pk, "selling_price": before["selling_price"]},
                     new={"unit_id": unit.pk, "selling_price": after["selling_price"]}, ip=ip)
    return unit


@transaction.atomic
def set_selling_unit_active(unit, user, active, *, ip=None):
    """Enable or disable a unit. Disabled units stay on record but cannot be selected for a sale."""
    if not user.can("products.manage"):
        raise CatalogError("You are not allowed to configure selling units.")
    unit = _lock_unit(unit)
    active = bool(active)
    if unit.active == active:
        return unit
    if active:
        if not unit.product.active:
            raise CatalogError("Turn the product on before enabling its selling units.")
        _clean_unit_volume(unit.product, unit.volume_ml, exclude_pk=unit.pk)    # no second active unit of this size
    unit.active = active
    try:
        with transaction.atomic():
            unit.save(update_fields=["active"])
    except IntegrityError as exc:
        raise CatalogError("Another active selling unit already uses this volume.") from exc
    audit.record("selling_unit.enabled" if active else "selling_unit.disabled", actor=user,
                 object_type="product", object_ref=unit.product_id,
                 new={"unit_id": unit.pk, "name": unit.name, "volume_ml": str(unit.volume_ml)}, ip=ip)
    return unit


def sellable_units(product):
    """The units a cashier may choose from: active units of an active product, smallest first."""
    if not product.active:
        return SellingUnit.objects.none()
    return SellingUnit.objects.filter(product=product, active=True).order_by("volume_ml", "id")


def get_sellable_unit(unit_id):
    """The one way the POS should resolve a chosen unit. Disabled units and inactive products are refused.

    The returned unit carries the stored price; a client-supplied price is never trusted.
    """
    unit = SellingUnit.objects.select_related("product").filter(pk=unit_id).first()
    if unit is None or not unit.active or not unit.product.active:
        raise CatalogError("That selling unit is not available.")
    return unit
