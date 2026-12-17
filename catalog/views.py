"""Manager/receiving screens for the catalogue: products, codes, packaging, shelves, suppliers, labels."""
from django.contrib import messages
from django.core.paginator import Paginator
from django.db import DatabaseError, transaction
from django.db.models import Count, F, Prefetch, Q
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_GET, require_POST

from accounts import services as auth_services
from core import audit
from core.decorators import perm_required
from core.http import bad, client_ip, login_required_json, post_json
from core.models import ShopSettings

from . import barcodes, codes, external_lookup, labels, services
from .forms import (BrandForm, CategoryForm, CodeForm, PackagingForm, ProductForm, SellingUnitForm, ShelfForm,
                    SupplierForm)
from .models import (Brand, Category, Packaging, Product, ProductCode, SellingUnit, Shelf, ShelfTransfer,
                     Supplier)

PAGE_SIZE = 50


def _flash_errors(request, exc):
    messages.error(request, str(exc))


# --- Manager home -----------------------------------------------------------------------------

@perm_required("dashboard.view", "stock.receive", "products.view")
def manage_home(request):
    """Home: one sales number, what needs attention, four shortcuts. Read-only; it changes no data."""
    from datetime import timedelta
    from decimal import Decimal

    from django.db.models import Sum
    from django.utils import timezone

    from inventory.models import Receiving
    from sales.models import Refund, Sale

    user = request.user
    pending = (Receiving.objects.filter(status=Receiving.PENDING).count()
               if user.can("stock.approve_receiving") else 0)
    low = (Product.objects.filter(active=True, reorder_level__gt=0, stock_qty__lte=F("reorder_level")).count()
           if user.can("stock.view") else 0)
    imported_inactive = 0
    if user.can("products.manage"):
        imported_inactive = (Product.objects.filter(
            active=False, description__startswith="Imported from ",
            receiving_items__qty_good__gt=0,
            receiving_items__receiving__status__in=(Receiving.PENDING, Receiving.POSTED),
        ).distinct().count())
    refunds = Refund.objects.filter(status=Refund.REQUESTED).count() if user.can("approve.refund") else 0

    sales_today = sales_last_week = delta = None
    if user.can("reports.sales.view"):
        today = timezone.localdate()

        def day_total(day):
            return (Sale.objects.filter(status=Sale.COMPLETED, completed_at__date=day)
                    .aggregate(t=Sum("total"))["t"] or Decimal("0.00"))

        sales_today = day_total(today)
        sales_last_week = day_total(today - timedelta(days=7))
        if sales_last_week:
            delta = ((sales_today - sales_last_week) / sales_last_week * 100).quantize(Decimal("1"))
    return render(request, "core/manage_home.html", {
        "shop_name": ShopSettings.load().shop_name, "is_manager": user.is_manager,
        "pending_receivings": pending, "low_count": low, "refund_count": refunds,
        "imported_inactive_count": imported_inactive,
        "sales_today": sales_today, "sales_last_week": sales_last_week, "sales_delta": delta})


# --- Products ---------------------------------------------------------------------------------

@perm_required("products.view")
def product_list(request):
    qs = Product.objects.select_related("brand", "category", "shelf")
    q = request.GET.get("q", "").strip()
    imported = request.GET.get("imported") == "1"
    if q:
        qs = qs.filter(Q(name__icontains=q) | Q(sku__icontains=q.upper()) | Q(brand__name__icontains=q)
                       | Q(codes__code=q.upper())).distinct()
    if request.GET.get("category"):
        qs = qs.filter(category_id=request.GET["category"]) if request.GET["category"].isdigit() else qs
    if request.GET.get("shelf"):
        qs = qs.filter(shelf_id=request.GET["shelf"]) if request.GET["shelf"].isdigit() else qs
    if request.GET.get("inactive") != "1" and not imported:
        qs = qs.filter(active=True)
    if imported:
        qs = qs.filter(active=False, description__startswith="Imported from ")
    if imported and request.GET.get("received") == "1":
        from inventory.models import Receiving

        qs = qs.filter(receiving_items__qty_good__gt=0,
                       receiving_items__receiving__status__in=(Receiving.PENDING, Receiving.POSTED)).distinct()
    page = Paginator(qs, PAGE_SIZE).get_page(request.GET.get("page"))
    page_query = request.GET.copy()
    page_query.pop("page", None)
    can_manage = request.user.can("products.manage")
    can_change_price = can_manage and request.user.can("products.change_price")
    can_change_cost = can_manage and request.user.can("products.change_cost")
    return render(request, "catalog/product_list.html", {
        "page": page, "q": q, "categories": Category.objects.filter(active=True), "shelves": Shelf.objects.filter(active=True),
        "show_cost": services.can_see_cost(request.user), "selected_category": request.GET.get("category", ""),
        "selected_shelf": request.GET.get("shelf", ""), "inactive": request.GET.get("inactive") == "1" or imported,
        "imported": imported, "received": request.GET.get("received") == "1",
        "can_select_products": (can_manage or can_change_cost or can_change_price
                                or request.user.can("stock.adjust") or request.user.can("shelves.manage")),
        "can_manage_products": can_manage, "can_change_price": can_change_price,
        "can_change_cost": can_change_cost, "can_adjust_stock": request.user.can("stock.adjust"),
        "can_manage_shelves": request.user.can("shelves.manage"),
        "can_manage_margin": can_change_price and can_change_cost,
        "needs_stock_approval": auth_services.needs_approval(request.user, "stock_adjust")
                               if request.user.can("stock.adjust") else False,
        "page_query": page_query.urlencode()})


@perm_required("products.manage")
def product_new(request):
    # The till links here for an unknown barcode (?barcode=...): the code rides along so only the name and price
    # need typing, and the code is attached when the product is saved.
    raw_scanned = ((request.POST.get("barcode") or request.GET.get("barcode", ""))
                   if request.method == "POST" else request.GET.get("barcode", ""))
    scanned = codes.from_scanner(raw_scanned)[:64]
    name = request.GET.get("name", "").strip()[:160]
    form = ProductForm(request.POST or None, request.FILES or None, user=request.user,
                       initial={"name": name} if name else None)
    if request.method == "POST" and form.is_valid():
        external_image = None
        image_warning = ""
        if scanned and request.POST.get("online_lookup_done") == "1" and not form.cleaned_data.get("image"):
            try:
                external_image, image_warning = services.fetch_external_product_image(scanned)
            except external_lookup.ExternalLookupError as exc:
                image_warning = f"Online product image could not be saved: {exc}"
        try:
            with transaction.atomic():
                product = services.create_product(form, request.user, ip=client_ip(request))
                if scanned:
                    services.add_code(product, scanned, request.user, ip=client_ip(request))
        except services.CatalogError as exc:
            form.add_error(None, str(exc))
        else:
            if external_image is not None:
                try:
                    product = services.save_external_product_image(
                        product, external_image, request.user, ip=client_ip(request))
                except (DatabaseError, OSError) as exc:
                    image_warning = f"Product was saved, but its online image could not be stored: {exc}"
            messages.success(request, f"Added {product.name}."
                             + (f" Barcode {scanned} saved." if scanned else " Now add its barcode or generate a code."))
            if image_warning:
                messages.warning(request, image_warning)
            if request.POST.get("save_and_add_another") == "1":
                return redirect("product-new")
            return redirect("product-detail", pk=product.pk)
    title = f"New product for barcode {scanned}" if scanned else "New product"
    return render(request, "core/form_page.html", {"title": title, "form": form, "back": "/manage/products/",
                                                   "submit": "Save product", "barcode_lookup": True,
                                                   "scanned_barcode": scanned,
                                                   "online_lookup_done": request.POST.get("online_lookup_done", "")
                                                   if request.method == "POST" else "",
                                                   "save_and_add_another": True})


@perm_required("products.view")
def product_detail(request, pk):
    product = get_object_or_404(Product.objects.select_related("brand", "category", "shelf", "supplier"), pk=pk)
    can_manage = request.user.can("products.manage")
    form = None
    if can_manage:
        form = ProductForm(request.POST or None, request.FILES or None, instance=product, user=request.user)
        if request.method == "POST" and form.is_valid():
            try:
                services.update_product(form, request.user, ip=client_ip(request))
            except services.CatalogError as exc:
                form.add_error(None, str(exc))
            else:
                messages.success(request, "Product saved.")
                return redirect("product-detail", pk=pk)
    from inventory.models import StockMovement
    movements = StockMovement.objects.filter(product=product).select_related("user")[:10]
    return render(request, "catalog/product_detail.html", {
        "product": product, "form": form, "codes": product.codes.select_related("packaging"),
        "packagings": product.packagings.all(), "code_form": CodeForm(product=product) if can_manage else None,
        "pack_form": PackagingForm(product=product) if can_manage else None, "movements": movements,
        "show_cost": services.can_see_cost(request.user), "stock_text": product.stock_text()})


@require_POST
@perm_required("products.manage")
def product_delete(request, pk):
    product = get_object_or_404(Product, pk=pk)
    try:
        services.deactivate_product(product, request.user, ip=client_ip(request))
        messages.success(request, f"Deleted {product.name}. It is now inactive.")
    except services.CatalogError as exc:
        _flash_errors(request, exc)
    return redirect("product-list")


def _json_permission_denied(request):
    audit.record("auth.area_denied", actor=request.user, object_type=request.path[:60],
                 ip=client_ip(request))
    return bad("Not allowed.", 403)


@login_required_json
@post_json
def api_product_price(request, pk, data):
    if not request.user.can("products.manage") or not request.user.can("products.change_price"):
        return _json_permission_denied(request)
    try:
        product = services.update_selling_price(pk, data.get("selling_price"), request.user, ip=client_ip(request))
    except Product.DoesNotExist:
        return bad("Product not found.", 404)
    except services.CatalogError as exc:
        return bad(str(exc))
    return JsonResponse({"ok": True, "selling_price": str(product.selling_price)})


@login_required_json
@post_json
def api_products_bulk(request, data):
    action = data.get("action")
    if not isinstance(action, str):
        return bad("Choose a supported bulk action.")
    permissions = {
        "activate": ("products.manage",), "deactivate": ("products.manage",), "delete": ("products.manage",),
        "set_buying_price": ("products.manage", "products.change_cost"),
        "set_selling_price": ("products.manage", "products.change_price"),
        "percentage_margin": ("products.manage", "products.change_price", "products.change_cost"),
        "fixed_margin": ("products.manage", "products.change_price", "products.change_cost"),
        "increase_selling_price": ("products.manage", "products.change_price"),
        "decrease_selling_price": ("products.manage", "products.change_price"),
        "stock": ("stock.adjust",), "shelf": ("shelves.manage",),
    }
    required = permissions.get(action)
    if required is None:
        return bad("Choose a supported bulk action.")
    if not all(request.user.can(permission) for permission in required):
        return _json_permission_denied(request)
    try:
        product_ids = services.clean_product_ids(data.get("product_ids"))
    except services.CatalogError as exc:
        return bad(str(exc))

    approval_tokens = {}
    from inventory.services import StockError

    if action == "stock":
        try:
            services.clean_bulk_stock_input(data.get("value"), data.get("mode"))
        except services.CatalogError as exc:
            return bad(str(exc))
        if auth_services.needs_approval(request.user, "stock_adjust"):
            username = data.get("approver_username", "")
            secret = data.get("approver_secret", "")
            if not isinstance(username, str) or not username.strip() or not isinstance(secret, str) or not secret:
                return bad("A supervisor or manager must approve this stock update.")
            existing_ids = set(Product.objects.filter(pk__in=product_ids).values_list("pk", flat=True))
            if existing_ids != set(product_ids):
                return bad("One or more selected products no longer exist. Refresh the list and try again.")
            for product_id in product_ids:
                try:
                    token, _ = auth_services.grant_approval(
                        action="stock_adjust", approver_username=username, secret=secret,
                        reason=data.get("reason") or "Bulk stock update", requester=request.user,
                        object_ref=str(product_id), ip=client_ip(request))
                except auth_services.AuthError as exc:
                    return bad(str(exc), 403)
                approval_tokens[product_id] = token

    try:
        result = services.bulk_manage_products(
            product_ids, request.user, action=action, value=data.get("value"), mode=data.get("mode"),
            reason=data.get("reason", ""), shelf_id=data.get("shelf_id"),
            approval_tokens=approval_tokens, ip=client_ip(request))
    except services.CatalogError as exc:
        return bad(str(exc))
    except StockError as exc:
        return bad(str(exc))
    return JsonResponse({"ok": True, **result})


@require_POST
@perm_required("products.manage")
def product_add_code(request, pk):
    product = get_object_or_404(Product, pk=pk)
    form = CodeForm(request.POST, product=product)
    if form.is_valid():
        try:
            services.add_code(product, form.cleaned_data["code"], request.user, kind=form.cleaned_data["kind"],
                              packaging=form.cleaned_data["packaging"], ip=client_ip(request))
            messages.success(request, "Code added. It can be scanned at the till straight away.")
        except services.CatalogError as exc:
            _flash_errors(request, exc)
    else:
        messages.error(request, "; ".join(e for errs in form.errors.values() for e in errs))
    return redirect("product-detail", pk=pk)


@require_POST
@perm_required("products.manage")
def product_generate_code(request, pk):
    product = get_object_or_404(Product, pk=pk)
    packaging = None
    if request.POST.get("packaging", "").isdigit():
        packaging = get_object_or_404(Packaging, pk=request.POST["packaging"], product=product)
    try:
        pc = services.generate_internal_code(product, request.user, packaging=packaging, ip=client_ip(request))
        messages.success(request, f"Generated code {pc.code}. Print its label from the Labels screen.")
    except services.CatalogError as exc:
        _flash_errors(request, exc)
    return redirect("product-detail", pk=pk)


@require_POST
@perm_required("products.manage")
def product_add_packaging(request, pk):
    product = get_object_or_404(Product, pk=pk)
    form = PackagingForm(request.POST, product=product)
    if form.is_valid():
        pack = form.save()
        audit.record("product.packaging_added", actor=request.user, object_type="product", object_ref=pk,
                     new={"name": pack.name, "units": pack.units_per_pack,
                          "price": str(pack.selling_price) if pack.selling_price is not None else None},
                     ip=client_ip(request))
        messages.success(request, f"Added {pack.name}.")
    else:
        messages.error(request, "; ".join(e for errs in form.errors.values() for e in errs))
    return redirect("product-detail", pk=pk)


@require_POST
@perm_required("products.manage")
def product_toggle_packaging(request, pk, pack_id):
    pack = get_object_or_404(Packaging, pk=pack_id, product_id=pk)
    pack.active = not pack.active
    pack.save(update_fields=["active"])
    audit.record("product.packaging_toggled", actor=request.user, object_type="product", object_ref=pk,
                 new={"packaging": pack.name, "active": pack.active}, ip=client_ip(request))
    return redirect("product-detail", pk=pk)


# --- Selling units (measures sold from an open bottle) -----------------------------------------

@perm_required("products.view")
def selling_units(request, pk):
    product = get_object_or_404(Product, pk=pk)
    can_manage = request.user.can("products.manage")
    can_create = can_manage and request.user.can("products.change_price")
    return render(request, "catalog/selling_units.html", {
        "product": product, "units": product.selling_units.all(), "can_manage": can_manage,
        "can_create": can_create, "can_price": request.user.can("products.change_price"),
        "form": SellingUnitForm(user=request.user) if can_create else None})


@require_POST
@perm_required("products.manage")
def selling_unit_add(request, pk):
    product = get_object_or_404(Product, pk=pk)
    form = SellingUnitForm(request.POST, user=request.user)
    if form.is_valid():
        d = form.cleaned_data
        try:
            unit = services.create_selling_unit(
                product, request.user, name=d["name"], volume_ml=d["volume_ml"],
                selling_price=d.get("selling_price"), active=d["active"], ip=client_ip(request))
        except services.CatalogError as exc:
            _flash_errors(request, exc)
        else:
            messages.success(request, f"Added {unit.name} ({unit.volume_ml} ml).")
    else:
        messages.error(request, "; ".join(e for errs in form.errors.values() for e in errs))
    return redirect("selling-units", pk=pk)


@perm_required("products.manage")
def selling_unit_edit(request, pk, unit_id):
    unit = get_object_or_404(SellingUnit.objects.select_related("product"), pk=unit_id, product_id=pk)
    form = SellingUnitForm(request.POST or None, user=request.user, unit=unit)
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        try:
            services.update_selling_unit(unit, request.user, name=d["name"], volume_ml=d["volume_ml"],
                                         selling_price=d.get("selling_price"), ip=client_ip(request))
        except services.CatalogError as exc:
            form.add_error(None, str(exc))
        else:
            messages.success(request, "Selling unit saved.")
            return redirect("selling-units", pk=pk)
    return render(request, "core/form_page.html", {
        "title": f"Edit {unit.name}: {unit.product.name}", "form": form, "back": f"/manage/products/{pk}/selling-units/",
        "submit": "Save selling unit",
        "subtitle": "Past sales keep the name, volume and price they were sold at. Changes apply to new sales only."})


@require_POST
@perm_required("products.manage")
def selling_unit_toggle(request, pk, unit_id):
    unit = get_object_or_404(SellingUnit, pk=unit_id, product_id=pk)
    try:
        unit = services.set_selling_unit_active(unit, request.user, not unit.active, ip=client_ip(request))
    except services.CatalogError as exc:
        _flash_errors(request, exc)
    else:
        messages.success(request, f"{unit.name} is now {'available' if unit.active else 'turned off'}.")
    return redirect("selling-units", pk=pk)


@perm_required("products.manage")
def lists(request):
    """Categories and brands on one screen."""
    cat_form, brand_form = CategoryForm(prefix="c"), BrandForm(prefix="b")
    if request.method == "POST":
        if "c-name" in request.POST:
            cat_form = CategoryForm(request.POST, prefix="c")
            if cat_form.is_valid():
                obj = cat_form.save()
                audit.record("category.created", actor=request.user, object_type="category", object_ref=obj.pk)
                return redirect("lists")
        elif "b-name" in request.POST:
            brand_form = BrandForm(request.POST, prefix="b")
            if brand_form.is_valid():
                obj = brand_form.save()
                audit.record("brand.created", actor=request.user, object_type="brand", object_ref=obj.pk)
                return redirect("lists")
    return render(request, "catalog/lists.html", {
        "cat_form": cat_form, "brand_form": brand_form,
        "categories": Category.objects.annotate(n=Count("products")), "brands": Brand.objects.annotate(n=Count("products"))})


# --- Suppliers --------------------------------------------------------------------------------

@perm_required("suppliers.manage")
def supplier_list(request):
    return render(request, "catalog/supplier_list.html", {"suppliers": Supplier.objects.annotate(n=Count("products"))})


@perm_required("suppliers.manage")
def supplier_edit(request, pk=None):
    supplier = get_object_or_404(Supplier, pk=pk) if pk else None
    form = SupplierForm(request.POST or None, instance=supplier)
    if request.method == "POST" and form.is_valid():
        obj = form.save()
        audit.record("supplier.saved", actor=request.user, object_type="supplier", object_ref=obj.pk,
                     new={"name": obj.name, "active": obj.active}, ip=client_ip(request))
        messages.success(request, "Supplier saved.")
        return redirect("supplier-list")
    return render(request, "core/form_page.html", {
        "title": "Edit supplier" if supplier else "New supplier", "form": form, "back": "/manage/suppliers/",
        "subtitle": "Suppliers are optional. Deactivate instead of deleting so past deliveries keep their supplier."})


# --- Shelves ----------------------------------------------------------------------------------

@perm_required("shelves.manage", "products.view")
def shelf_list(request):
    return render(request, "catalog/shelf_list.html", {
        "shelves": Shelf.objects.annotate(n=Count("products")), "can_manage": request.user.can("shelves.manage"),
        "unassigned": Product.objects.filter(active=True, shelf__isnull=True).count()})


@perm_required("shelves.manage")
def shelf_edit(request, pk=None):
    shelf = get_object_or_404(Shelf, pk=pk) if pk else None
    form = ShelfForm(request.POST or None, instance=shelf)
    if request.method == "POST" and form.is_valid():
        obj = form.save()
        audit.record("shelf.saved", actor=request.user, object_type="shelf", object_ref=obj.pk,
                     new={"code": obj.code, "active": obj.active}, ip=client_ip(request))
        messages.success(request, "Shelf saved.")
        return redirect("shelf-detail", pk=obj.pk)
    return render(request, "core/form_page.html", {"title": "Edit shelf" if shelf else "New shelf", "form": form,
                                                   "back": "/manage/shelves/"})


@perm_required("shelves.manage", "products.view")
def shelf_detail(request, pk):
    shelf = get_object_or_404(Shelf, pk=pk)
    can_manage = request.user.can("shelves.manage")
    if request.method == "POST":
        if not can_manage:
            return render(request, "core/forbidden.html", status=403)
        ids = [int(i) for i in request.POST.getlist("product") if i.isdigit()]
        target = None
        if request.POST.get("target"):
            target = get_object_or_404(Shelf, pk=request.POST["target"]) if request.POST["target"].isdigit() else None
        # "Add by code": scan or type a code to put that product on this shelf.
        scan = request.POST.get("scan", "").strip()
        if scan:
            hit = services.find_by_code(scan)
            if hit is None:
                messages.error(request, f"No active product has the code {scan.upper()}.")
                return redirect("shelf-detail", pk=pk)
            ids, target = [hit.product_id], shelf
        if not ids:
            messages.error(request, "Choose at least one product.")
            return redirect("shelf-detail", pk=pk)
        try:
            n = services.move_products_to_shelf(list(Product.objects.filter(pk__in=ids)), target, request.user,
                                                ip=client_ip(request))
            messages.success(request, f"{n} product{'s' if n != 1 else ''} moved to {target.code if target else 'no shelf'}.")
        except services.CatalogError as exc:
            _flash_errors(request, exc)
        return redirect("shelf-detail", pk=pk)
    products = shelf.products.filter(active=True).select_related("brand")
    return render(request, "catalog/shelf_detail.html", {
        "shelf": shelf, "products": products, "can_manage": can_manage,
        "other_shelves": Shelf.objects.filter(active=True).exclude(pk=pk),
        "history": ShelfTransfer.objects.filter(Q(from_shelf=shelf) | Q(to_shelf=shelf)).select_related(
            "product", "from_shelf", "to_shelf", "user")[:15]})


# --- Labels -----------------------------------------------------------------------------------

@perm_required("labels.print")
def label_select(request):
    return render(request, "catalog/label_select.html", {
        "shelves": Shelf.objects.filter(active=True).annotate(n=Count("products")),
        "sizes": labels.size_choices(), "default_size": labels.DEFAULT_SIZE,
        "preselect": request.GET.get("product", "")})


@require_GET
@perm_required("labels.print")
def label_print(request):
    """Render a printable sheet. Products come from a shelf, a list of ids, or scanned/typed codes."""
    products = []
    shelf_id, ids, codes_text = request.GET.get("shelf"), request.GET.getlist("product"), request.GET.get("codes", "")
    if shelf_id and shelf_id.isdigit():
        products = list(Product.objects.filter(shelf_id=shelf_id, active=True))
    else:
        found = {}
        for pid in ids:
            if pid.isdigit():
                for p in Product.objects.filter(pk=pid, active=True):
                    found[p.pk] = p
        for raw in codes_text.replace(",", "\n").splitlines():
            hit = services.find_by_code(raw)
            if hit:
                found[hit.product_id] = hit.product
        products = list(found.values())
    if not products:
        messages.error(request, "No matching active products. Scan or type codes, or choose a shelf.")
        return redirect("label-select")
    try:
        copies = max(1, min(labels.MAX_COPIES, int(request.GET.get("copies", 1))))
    except ValueError:
        copies = 1
    if len(products) * copies > labels.MAX_LABELS:
        messages.error(request, f"That is more than {labels.MAX_LABELS} labels at once. Print in smaller batches.")
        return redirect("label-select")
    params = {"price": "price", "brand": "brand", "shelf": "showshelf", "barcode": "barcode", "qr": "qr", "code": "code"}
    opts = {k: request.GET.get(param) == "1" for k, param in params.items()}
    if not any(opts.values()):  # nothing ticked: sensible defaults
        opts = {"price": True, "brand": False, "shelf": False, "barcode": True, "qr": False, "code": True}
    if opts["price"] and not request.user.can("products.view"):
        opts["price"] = False
    size = labels.size_info(request.GET.get("size", labels.DEFAULT_SIZE))
    items = []
    for product in products:
        code = services.label_code_for(product)
        try:
            bars = barcodes.barcode_svg(code) if opts["barcode"] else ""
            qr = barcodes.qr_svg(code) if opts["qr"] else ""
        except (RuntimeError, ValueError) as exc:
            messages.error(request, f"Cannot draw the code for {product.name}: {exc}")
            return redirect("label-select")
        items.append({"product": product, "code": code, "bars": bars, "qr": qr,
                      "shelf": product.shelf.code if product.shelf_id else ""})
    sheet = [item for item in items for _ in range(copies)]
    if size["page"]:
        page_capacity = size["cols"] * size["rows"]
        pages = [sheet[start:start + page_capacity] for start in range(0, len(sheet), page_capacity)]
    else:
        pages = [sheet]
    audit.record("labels.printed", actor=request.user, object_type="labels",
                 new={"products": len(items), "copies": copies, "size": size["key"], "shelf": shelf_id or None},
                 ip=client_ip(request))
    return render(request, "catalog/label_sheet.html", {"sheet": sheet, "pages": pages, "size": size, "opts": opts,
                                                        "shop": ShopSettings.load().shop_name})


# --- JSON for the POS and receiving scan fields -------------------------------------------------

def _product_json(product, packaging=None, code=None):
    unit = product.selling_price
    if code is None:
        product_codes = product.codes.all()
        code = next((item.code for item in product_codes if item.kind == ProductCode.KIND_BARCODE), product.sku)
    return {
        "product_id": product.pk, "name": product.name, "sku": product.sku, "brand": product.brand.name if product.brand_id else "",
        "base_unit": product.base_unit, "unit_price": str(unit),
        "pack": ({"id": packaging.pk, "name": packaging.name, "units": packaging.units_per_pack,
                  "price": str(packaging.price)} if packaging else None),
        "price": str(packaging.price if packaging else unit), "units": packaging.units_per_pack if packaging else 1,
        "stock": product.stock_qty, "code": code, "image": product.image_url}


@require_GET
@login_required_json
def api_lookup(request):
    """Read-only exact local code lookup for receiving and catalogue screens."""
    if not (request.user.can("sales.make") or request.user.can("stock.receive") or request.user.can("products.view")):
        return JsonResponse({"ok": False, "error": "Not allowed."}, status=403)
    hit = services.find_by_code(request.GET.get("code", ""))
    if hit is None:
        return JsonResponse({"ok": False, "error": "Code not found."}, status=404)
    return JsonResponse({"ok": True, "item": _product_json(hit.product, hit.packaging, hit.code)})


@login_required_json
@post_json
def api_product_lookup(request, data):
    """Return external product details for a manager's add form without creating a catalogue record."""
    if not request.user.can("products.manage"):
        return JsonResponse({"ok": False, "error": "Not allowed."}, status=403)
    code = codes.from_scanner(data.get("code", ""))
    if not external_lookup.is_supported_gtin(code):
        return JsonResponse({"ok": False, "error": "Scan a valid product barcode to look it up."}, status=400)
    try:
        details = external_lookup.lookup_barcode(code)
    except external_lookup.ExternalLookupError as exc:
        return JsonResponse({"ok": False, "error": str(exc)}, status=503)
    if details is None:
        return JsonResponse({"ok": False, "error": "No matching product was found online."}, status=404)
    capacity = details.get("bottle_capacity_ml")
    return JsonResponse({
        "ok": True,
        "barcode": code,
        "product": {
            "name": details["name"],
            "brand": details.get("brand", ""),
            "bottle_capacity_ml": str(capacity) if capacity is not None else "",
            "image_available": bool(details.get("image_urls")),
            "source": details.get("source", ""),
            "warning": details.get("metadata_warning", ""),
        },
    })


@login_required_json
@post_json
def api_scan(request, data):
    """Resolve a POS or receiving scan, importing an external match as inactive when it is not in the catalogue."""
    if not (request.user.can("sales.make") or request.user.can("stock.receive")):
        return JsonResponse({"ok": False, "error": "Not allowed."}, status=403)
    receiving_scan = data.get("receiving") is True
    if receiving_scan and not request.user.can("stock.receive"):
        return JsonResponse({"ok": False, "error": "Not allowed."}, status=403)
    raw_code = data.get("code", "")
    scan_metadata = codes.parse_gs1(raw_code)
    hit = services.find_by_code(raw_code, include_inactive=receiving_scan)
    if hit:
        product = hit.product
        reference_price = None
        # A local barcode match is authoritative. During receiving only, try one cached public lookup
        # when its image is missing; never overwrite the shop's product name or approved selling price.
        if receiving_scan and not product.image_url:
            product, reference_price = services.enrich_missing_product_image(
                product, raw_code, request.user, ip=client_ip(request))
        response = {"ok": True, "item": _product_json(product, hit.packaging, hit.code),
                    "scan": scan_metadata}
        if reference_price:
            response["online_reference_price"] = reference_price
        return JsonResponse(response)

    try:
        imported = services.import_external_product(raw_code, request.user, ip=client_ip(request))
    except external_lookup.ExternalLookupError as exc:
        return JsonResponse({"ok": False, "error": str(exc)}, status=503)

    if imported:
        product, created = imported
        if not product.active:
            code = codes.from_scanner(raw_code)
            instruction = (
                "A manager must set the price and activate it before selling it. "
                "Stock can still be received while inactive."
            )
            if created:
                message = f"Found online: {product.name} ({code}). Saved inactive. {instruction}"
            else:
                message = f"{product.name} ({code}) is already saved but inactive. {instruction}"
            warning = getattr(product, "_external_metadata_warning", "")
            if warning:
                message += f" {warning}"
            external_details = getattr(product, "_external_lookup_details", {}) or {}
            reference_price = None
            if external_details.get("reference_price") is not None:
                reference_price = {"amount": str(external_details["reference_price"]),
                                   "currency": external_details.get("reference_price_currency") or "unknown",
                                   "source": external_details.get("source", "public product database")}
            return JsonResponse({"ok": True, "external_import": True, "needs_setup": True,
                                 "message": message, "item": _product_json(product, code=code),
                                 "scan": scan_metadata, "online_reference_price": reference_price})
        hit = services.find_by_code(raw_code)
        if hit:
            return JsonResponse({"ok": True, "item": _product_json(hit.product, hit.packaging, hit.code),
                                 "scan": scan_metadata})

    unknown = services.unknown_code_response(request.user, raw_code)
    unknown["scan"] = scan_metadata
    return JsonResponse(unknown, status=404)


@require_GET
@login_required_json
def api_selling_units(request, pk):
    """The measures a cashier may choose for a product: active units only, with their stored prices."""
    if not (request.user.can("sales.make") or request.user.can("products.view")):
        return JsonResponse({"ok": False, "error": "Not allowed."}, status=403)
    product = get_object_or_404(Product, pk=pk)
    units = services.sellable_units(product)
    return JsonResponse({"ok": True, "product_id": product.pk, "units": [
        {"id": u.pk, "name": u.name, "volume_ml": str(u.volume_ml), "price": str(u.selling_price)} for u in units]})


@require_GET
@login_required_json
def api_search(request):
    """Name/brand/code search for the POS search box (F2) and receiving."""
    if not (request.user.can("sales.make") or request.user.can("stock.receive") or request.user.can("products.view")):
        return JsonResponse({"ok": False, "error": "Not allowed."}, status=403)
    include_inactive = request.GET.get("receiving") == "1"
    if include_inactive and not request.user.can("stock.receive"):
        return JsonResponse({"ok": False, "error": "Not allowed."}, status=403)
    q = request.GET.get("q", "").strip()
    try:
        offset = int(request.GET.get("offset", "0"))
    except ValueError:
        return JsonResponse({"ok": False, "error": "Invalid product-list offset."}, status=400)
    if offset < 0:
        return JsonResponse({"ok": False, "error": "Invalid product-list offset."}, status=400)
    if not q and request.GET.get("browse") != "1":
        return JsonResponse({"ok": True, "items": [], "has_more": False, "next_offset": offset})
    qs = Product.objects.all() if include_inactive else Product.objects.filter(active=True)
    if q:
        qs = qs.filter(Q(name__icontains=q) | Q(brand__name__icontains=q) | Q(sku__icontains=q.upper())
                       | Q(codes__code__startswith=q.upper()))
    category = request.GET.get("category", "")
    if category.isdecimal():
        qs = qs.filter(category_id=int(category))
    rows = list(qs.distinct().select_related("brand").prefetch_related(
        Prefetch("codes", queryset=ProductCode.objects.order_by("kind", "code")))
        .order_by("name", "pk")[offset:offset + 21])
    has_more = len(rows) > 20
    items = rows[:20]
    data = {"ok": True, "items": [_product_json(p) for p in items],
            "has_more": has_more, "next_offset": offset + len(items)}
    if request.GET.get("browse") == "1" and not offset:
        data["categories"] = list(Product.objects.filter(active=True, category__active=True)
                                  .values_list("category_id", "category__name")
                                  .order_by("category__name").distinct())
        pictures = {}  # one product photo to represent each category
        for p in Product.objects.filter(active=True, category__active=True).exclude(image="").order_by("name"):
            if not pictures.get(p.category_id):
                pictures[p.category_id] = p.image_url
        data["category_images"] = pictures
    return JsonResponse(data)
