"""JSON endpoints for the POS sales screen (/api/sales/...). The screen itself is built in the second half
of Phase 3; these are the calls it makes. Every endpoint needs a signed-in cashier with an open shift."""
from functools import wraps
import re

from django.conf import settings
from django.db import transaction
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_GET

from accounts import services as auth_services
from catalog import barcodes, codes, external_lookup, services as catalog_services
from core import audit
from core.http import bad, client_ip, login_required_json, post_json
from core.models import ReceiptAgentDevice, ShopSettings
from tills.models import CashierShift

from . import (
    cashup, daraja, etims, mpesa_rules, mpesa_services, printing, receipt, refunds, relay, rules, services, shortcuts, tax,
)
from .models import ReceiptPrintJob, Sale



def _guard(view):
    """Resolve the cashier's open shift once and turn rule errors into clean JSON errors."""
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        try:
            shift = services.open_shift_for(request.user, request.session.get("pos_till"))
            return view(request, *args, shift=shift, **kwargs)
        except services.ApprovalNeeded as exc:
            return JsonResponse({"ok": False, "error": str(exc),
                                 "approval_required": {"action": exc.action, "label": exc.label,
                                                       "object_ref": exc.object_ref, "detail": exc.detail}},
                                status=409)
        except services.NotAllowed as exc:
            return bad(str(exc), 403)
        except services.SaleError as exc:
            return bad(str(exc), 400)

    return wrapper


def _item_json(item):
    product = item.product
    return {
        "id": item.pk, "ref": rules.item_ref(item.sale_id, item.pk), "product_id": item.product_id,
        "name": item.product_name, "pack": item.pack_name, "units": item.units_per_sale_unit,
        "selling_unit": item.selling_unit_name, "volume_per_unit_ml": str(item.volume_per_unit_ml)
        if item.volume_per_unit_ml is not None else None,
        "total_volume_ml": str(item.total_volume_ml) if item.total_volume_ml is not None else None,
        "quantity": item.quantity, "list_price": str(item.list_price), "unit_price": str(item.unit_price),
        "discount": str(item.discount), "line_total": str(item.line_total), "stock": product.stock_qty,
        "base_unit": product.base_unit, "shelf": product.shelf.code if product.shelf_id else "",
        "price_changed": item.unit_price != item.list_price, "image": product.image_url,
    }


def cart_payload(sale):
    if sale is None:
        return {"id": None, "ref": None, "customer": "", "customer_pin": "", "items": [], "count": 0,
                "subtotal": "0.00", "discount": "0.00", "total": "0.00", "vat_included": None}
    items = list(sale.items.select_related("product", "product__shelf"))
    vat = None
    shop = ShopSettings.load()
    if shop.vat_registered:
        _, _, vat_total = tax.summarize(
            (i.product.tax_class, tax.rate_for(i.product.tax_class, shop.vat_standard_rate), i.line_total) for i in items)
        vat = str(vat_total)
    return {"vat_included": vat, "id": sale.pk, "ref": rules.sale_ref(sale.pk), "customer": sale.customer_name,
            "customer_pin": sale.customer_pin,
            "items": [_item_json(i) for i in items], "count": sum(i.quantity for i in items),
            "subtotal": str(sale.subtotal), "discount": str(sale.discount_total), "total": str(sale.total)}


def _cart(request, shift, **extra):
    return JsonResponse({"ok": True, "cart": cart_payload(services.active_sale(request.user, shift)), **extra})


@require_GET
@login_required_json
@_guard
def cart(request, shift):
    return _cart(request, shift)


@login_required_json
@post_json
@_guard
def cart_add(request, data, shift):
    code = data.get("code")
    quantity = data.get("quantity", 1)
    if code:
        compact = re.fullmatch(r"\s*(\d+)\s*\*\s*([A-Za-z0-9._-]{2,40})\s*", str(code))
        if compact:
            quantity = compact.group(1)
            code = compact.group(2)
    if code and request.user.can("sales.make") and catalog_services.find_by_code(code) is None:
        try:
            imported = catalog_services.import_external_product(code, request.user, ip=client_ip(request))
        except external_lookup.ExternalLookupError as exc:
            return JsonResponse({"ok": False, "error": str(exc)}, status=503)
        if imported:
            product, created = imported
            if not product.active:
                scanned_code = codes.from_scanner(code)
                if created:
                    message = (f"Found online: {product.name} ({scanned_code}). Saved inactive. A manager must set "
                               "the price, activate it and receive stock before sale.")
                else:
                    message = (f"{product.name} ({scanned_code}) is already saved but inactive. A manager must set "
                               "the price, activate it and receive stock before sale.")
                warning = getattr(product, "_external_metadata_warning", "")
                if warning:
                    message += f" {warning}"
                return JsonResponse({"ok": True, "external_import": True, "needs_setup": True,
                                     "message": message,
                                     "item": {"product_id": product.pk, "name": product.name, "code": scanned_code}})
    sale, line = services.add_item(
        request.user, shift, code=code, product_id=data.get("product_id"),
        packaging_id=data.get("packaging_id"), selling_unit_id=data.get("selling_unit_id"),
        quantity=quantity)
    return _cart(request, shift, added=line.pk)


@login_required_json
@post_json
@_guard
def cart_quantity(request, data, shift):
    services.set_quantity(request.user, shift, data.get("item_id"), data.get("quantity"),
                          approval_token=data.get("approval_token"))
    return _cart(request, shift)


@login_required_json
@post_json
@_guard
def cart_remove(request, data, shift):
    services.remove_item(request.user, shift, data.get("item_id"), approval_token=data.get("approval_token"),
                         reason=str(data.get("reason") or ""))
    return _cart(request, shift)


@login_required_json
@post_json
@_guard
def cart_discount(request, data, shift):
    services.apply_discount(request.user, shift, data.get("item_id"), amount=data.get("amount"),
                            percent=data.get("percent"), approval_token=data.get("approval_token"))
    return _cart(request, shift)


@login_required_json
@post_json
@_guard
def cart_price(request, data, shift):
    services.change_price(request.user, shift, data.get("item_id"), data.get("price"),
                          approval_token=data.get("approval_token"))
    return _cart(request, shift)


@login_required_json
@post_json
@_guard
def cart_customer(request, data, shift):
    services.set_customer(request.user, shift, data.get("name"), pin=data.get("pin"))
    return _cart(request, shift)


@login_required_json
@post_json
@_guard
def shift_unrestricted(request, data, shift):
    enabled = data.get("enabled")
    if not isinstance(enabled, bool):
        return bad("Choose whether unrestricted selling should be enabled.")
    services.set_unrestricted_selling(request.user, shift, enabled,
                                      approval_token=data.get("approval_token"))
    return JsonResponse({"ok": True, "enabled": shift.unrestricted_selling})


@login_required_json
@post_json
@_guard
def cart_void(request, data, shift):
    services.void_sale(request.user, shift, approval_token=data.get("approval_token"),
                       reason=str(data.get("reason") or ""))
    return _cart(request, shift)


@login_required_json
@post_json
@_guard
def cart_hold(request, data, shift):
    services.hold_sale(request.user, shift, data.get("label"))
    return _cart(request, shift)


@require_GET
@login_required_json
@_guard
def held_list(request, shift):
    rows = [{"id": s.pk, "label": s.hold_label, "cashier": s.cashier.display_name, "total": str(s.total),
             "items": sum(i.quantity for i in s.items.all()), "held_at": s.held_at.isoformat() if s.held_at else None}
            for s in services.held_sales(request.user, shift)]
    return JsonResponse({"ok": True, "held": rows})


@login_required_json
@post_json
@_guard
def held_resume(request, data, shift):
    services.resume_held(request.user, shift, data.get("sale_id"))
    return _cart(request, shift)


@login_required_json
@post_json
@_guard
def checkout_cash(request, data, shift):
    sale = services.checkout_cash(request.user, shift, data.get("tendered"),
                                  approval_token=data.get("approval_token"))
    payment = sale.payments.first()
    # The sale is saved. Queue the physical drawer pulse only after the payment transaction committed.
    drawer = _queue_drawer_kick_if_needed(sale, request.user)
    sub = etims.submit(sale.pk)
    etims.submit_pending(3)
    return JsonResponse({"ok": True, "sale_id": sale.pk, "number": sale.number, "total": str(sale.total),
                         "change": str(payment.change_given), "cart": cart_payload(None),
                         "drawer_job_id": drawer.get("print_job_id"),
                         "drawer_status": drawer.get("print_status"),
                         "drawer_note": drawer.get("note", ""),
                         "etims": sub.status if sub else None, "etims_note": sub.last_error if sub else ""})


def _queue_drawer_kick_if_needed(sale, requested_by):
    """Queue one printer-driven drawer pulse after a completed sale containing cash.

    M-PESA-only sales never open the physical cash drawer. The worker sends the ESC/POS
    pulse to the till's configured XP-Q80B (or paired local printer agent).
    """
    if not sale.payments.filter(method="CASH").exists():
        return {}
    target = ReceiptPrintJob.LOCAL_AGENT if printing.receipt_agent_enabled(sale.till_id) else ReceiptPrintJob.SERVER
    if target != ReceiptPrintJob.LOCAL_AGENT and not printing.configured_printer():
        return {"note": "Sale completed, but no receipt printer is configured for automatic drawer opening."}
    job = ReceiptPrintJob.objects.create(
        sale=sale, requested_by=requested_by, kind=ReceiptPrintJob.DRAWER, payload={}, target=target,
    )
    audit.record("cash_drawer.auto_kick_queued", actor=requested_by, object_type="sale",
                 object_ref=sale.pk, reason="Cash payment completed", till_number=sale.till.number)
    return {"print_job_id": job.pk, "print_status": job.status}


def _queue_receipt_if_needed(request, sale, requested_by, payload, duplicate):
    desktop = request.headers.get("X-WinesPOS-Client") == "desktop"
    if desktop and not printing.receipt_agent_device_enabled_for_till(sale.till_id):
        return {}
    target = ReceiptPrintJob.LOCAL_AGENT if printing.receipt_agent_enabled(sale.till_id) else ReceiptPrintJob.SERVER
    if target != ReceiptPrintJob.LOCAL_AGENT and not printing.configured_printer():
        return {}
    job = ReceiptPrintJob.objects.create(
        sale=sale,
        requested_by=requested_by,
        kind=ReceiptPrintJob.DUPLICATE if duplicate else ReceiptPrintJob.ORIGINAL,
        payload=payload,
        target=target,
    )
    return {"print_job_id": job.pk, "print_status": job.status}


def _receipt_response(request, sale, duplicate, requested_by):
    data, lines = receipt.render(sale, duplicate=duplicate)
    qr = (data.get("etims") or {}).get("qr_text") or ""
    qr_svg = barcodes.qr_svg(qr) if qr else ""
    response = {
        "ok": True,
        "receipt": data,
        "lines": lines,
        "paper_mm": data["paper_mm"],
        "qr_svg": qr_svg,
        "desktop_print": request.headers.get("X-WinesPOS-Client") == "desktop",
    }
    queued = _queue_receipt_if_needed(
        request, sale, requested_by, {"lines": lines, "paper_mm": data["paper_mm"], "qr_svg": qr_svg}, duplicate,
    )
    response["desktop_print"] = response["desktop_print"] and "print_job_id" not in queued
    response.update(queued)
    result = JsonResponse(response)
    result["Cache-Control"] = "no-store"
    return result


@login_required_json
@post_json
@_guard
@transaction.atomic
def cash_drawer_open(request, data, shift):
    if not request.user.can("cashdrawer.open"):
        return bad("You are not allowed to open the cash drawer.", 403)

    target = ReceiptPrintJob.LOCAL_AGENT if printing.receipt_agent_enabled(shift.till_id) else ReceiptPrintJob.SERVER
    if target == ReceiptPrintJob.SERVER and not printing.configured_printer():
        return bad("Configure a receipt printer or pair an active till printer agent before opening the drawer.", 400)

    job = ReceiptPrintJob.objects.create(
        sale=None,
        till=shift.till,
        requested_by=request.user,
        kind=ReceiptPrintJob.DRAWER,
        payload={},
        target=target,
    )
    audit.record(
        "cash_drawer.open_requested",
        actor=request.user,
        object_type="till",
        object_ref=shift.till.number,
        new={"job_id": job.pk, "target": target},
        ip=client_ip(request),
        till_number=shift.till.number,
    )
    return JsonResponse({"ok": True, "print_job_id": job.pk, "print_status": job.status})


@require_GET
@login_required_json
@_guard
@transaction.atomic
def receipt_original(request, sale_id, shift):
    """First print for the cashier who made the sale. After that, only a reprint (a marked duplicate)."""
    sale = services.mark_original_printed(request.user, sale_id)
    return _receipt_response(request, receipt.get_completed(sale.pk), duplicate=False, requested_by=request.user)


@login_required_json
@post_json
@_guard
@transaction.atomic
def receipt_reprint(request, sale_id, data, shift):
    sale = services.mark_reprint(request.user, sale_id, ip=client_ip(request))
    return _receipt_response(request, receipt.get_completed(sale.pk), duplicate=True, requested_by=request.user)


@require_GET
@login_required_json
@_guard
def receipt_print_job_status(request, job_id, shift):
    job = ReceiptPrintJob.objects.select_related("sale").filter(pk=job_id).first()
    if job is None:
        return bad("Print job not found.", 404)
    if job.requested_by_id != request.user.pk and not request.user.can("receipts.reprint"):
        return bad("You are not allowed to check this print job.", 403)
    return JsonResponse({"ok": True, "status": job.status, "error": job.error})


@require_GET
@login_required_json
@_guard
def shift_summary(request, shift):
    if not (request.user.can("shifts.view_own") or request.user.can("shifts.view_all")):
        return bad("You are not allowed to see shift information.", 403)
    return JsonResponse({"ok": True, "shift": services.shift_summary(shift)})


@require_GET
@login_required_json
@_guard
def my_sales(request, shift):
    """The cashier's own completed sales on this shift (newest first), so a receipt can be found and printed."""
    if not (request.user.can("sales.view_own") or request.user.can("sales.view_all")):
        return bad("You are not allowed to see sales.", 403)
    qs = Sale.objects.filter(shift=shift, status=Sale.COMPLETED)
    if not request.user.can("sales.view_all"):
        qs = qs.filter(cashier=request.user)
    rows = [{"id": x.pk, "number": x.number, "total": str(x.total), "customer": x.customer_name,
             "time": x.completed_at.isoformat(), "printed": x.printed_at is not None}
            for x in qs.order_by("-completed_at")[:15]]
    return JsonResponse({"ok": True, "sales": rows})


@require_GET
@login_required_json
@_guard
def pos_config(request, shift):
    """Everything the sales screen needs at start-up."""
    shop = ShopSettings.load()
    try:
        keys = shortcuts.merged(shop.pos_shortcuts)
    except shortcuts.ShortcutError:
        keys = dict(shortcuts.DEFAULTS)         # a bad saved setting must never lock the till
    user = request.user
    scanner_mode = (ReceiptAgentDevice.objects.filter(tills=shift.till, active=True)
                    .values_list("scanner_mode", flat=True).first()
                    or ReceiptAgentDevice.SCANNER_USB_CAMERA)
    return JsonResponse({
        "ok": True, "shop": shop.shop_name, "till": shift.till.name, "till_number": shift.till.number,
        "scanner_mode": scanner_mode,
        "cashier": user.display_name, "authorized_by": shift.authorized_by.display_name,
        "owner": auth_services.is_exempt(user),
        "unrestricted_selling": shift.unrestricted_selling,
        "shortcuts": keys, "actions": shortcuts.ACTIONS,
        "can": {"hold": user.can("sales.hold"), "reprint": user.can("receipts.reprint"),
                "refund": user.can("refunds.request"), "approve_refund": refunds.can_approve(user),
                "discount": user.can("discount.apply") or auth_services.is_exempt(user),
                "cash_drawer": user.can("cashdrawer.open"),
                "shift": user.can("shifts.view_own") or user.can("shifts.view_all")},
        "vat": shop.vat_registered,
        "etims": etims.enabled(),
        "payment_methods": [{"code": "CASH", "label": "Cash", "enabled": True},
                            {"code": "MPESA", "label": "M-PESA (Till or phone request)", "enabled": True},
                            {"code": "CARD", "label": "Card (next update)", "enabled": False},
                            {"code": "BANK", "label": "Bank transfer (next update)", "enabled": False}],
        "mpesa": {"stk": daraja.configured(), "till_capture": daraja.callbacks_ready()},
        "approval_minutes": settings.APPROVAL_TOKEN_MINUTES,
    })


@ensure_csrf_cookie
@require_GET
def pos_page(request):
    """The cashier's sales screen. Only reachable by a signed-in cashier with an open shift on this till."""
    if not request.user.is_authenticated or not request.user.can("sales.make"):
        return redirect("/app/pos/")
    till_number = request.session.get("pos_till")
    if not till_number or not CashierShift.objects.filter(
            till__number=till_number, cashier=request.user, closed_at__isnull=True).exists():
        return redirect("/app/pos/")
    scanner_mode = (ReceiptAgentDevice.objects.filter(tills__number=till_number, active=True)
                    .values_list("scanner_mode", flat=True).first()
                    or ReceiptAgentDevice.SCANNER_USB_CAMERA)
    return render(request, "sales/pos.html", {"shop_name": ShopSettings.load().shop_name,
                                              "till_number": till_number, "scanner_mode": scanner_mode,
                                              "can_receive_stock": request.user.can("stock.receive")})


def reprint_page(request, sale_id):
    """Manager/supervisor reprint from the Tills & sales screen. Always a marked, audited duplicate."""
    from django.http import HttpResponseNotAllowed
    from core.decorators import perm_required

    @perm_required("receipts.reprint")
    def inner(request):
        if request.method != "POST":
            return HttpResponseNotAllowed(["POST"])
        try:
            sale = services.mark_reprint(request.user, sale_id, ip=client_ip(request))
        except services.SaleError as exc:
            return bad(str(exc), 400)
        data, lines = receipt.render(receipt.get_completed(sale.pk), duplicate=True)
        qr = (data.get("etims") or {}).get("qr_text") or ""
        mm = 58 if data["paper_mm"] == 58 else 80
        return render(request, "sales/receipt_print.html", {
            "number": data["number"], "text": "\n".join(lines), "mm": mm, "inner": mm - 4,
            "font": 11 if mm == 58 else 10, "qr": barcodes.qr_svg(qr) if qr else "",
            "return_url": reverse("manage-sale-detail", kwargs={"pk": sale.pk})})

    return inner(request)


# --- Phase 4A: M-PESA --------------------------------------------------------------------------------

def _mpesa_row(txn, total):
    from django.utils import timezone
    return {"id": txn.pk, "receipt": txn.trans_id, "amount": str(txn.amount), "name": txn.customer_name,
            "who": mpesa_rules.phone_hint(txn.payer_ref),
            "time": timezone.localtime(txn.created_at).strftime("%H:%M"),
            "matches": total is not None and txn.amount == total}


@require_GET
@login_required_json
@_guard
def mpesa_recent(request, shift):
    """Confirmed payments nobody has used yet. Exact matches for the current sale come first."""
    try:
        total = mpesa_services._cart_total(request.user, shift)[1]
    except services.SaleError:
        total = None
    rows = mpesa_services.recent_unmatched(request.user, shift)
    rows.sort(key=lambda t: (total is None or t.amount != total))       # stable: newest first inside each group
    return JsonResponse({"ok": True, "total": str(total) if total is not None else None,
                         "payments": [_mpesa_row(t, total) for t in rows]})


def _relay_status():
    from django.utils import timezone
    st = relay.status()
    return {"enabled": st["enabled"], "failing": st["failing"], "error": st["error"],
            "last_ok": timezone.localtime(st["last_ok"]).strftime("%H:%M") if st["last_ok"] else ""}


@login_required_json
@post_json
@_guard
def mpesa_pull(request, data, shift):
    """"Get latest payments": ask the online server for payments Safaricom confirmed that this PC has not stored yet."""
    manual = bool(data.get("manual"))
    try:
        totals = relay.pull_for_till(request.user, hours=24 if manual else 3, max_pages=5 if manual else 2,
                                     throttle=not manual)
    except relay.RelayError as exc:
        return JsonResponse({"ok": False, "error": str(exc), "status": _relay_status()})
    return JsonResponse({"ok": True, "checked": totals is not None, "new": totals["new"] if totals else 0,
                         "status": _relay_status()})


@require_GET
@login_required_json
@_guard
def mpesa_find(request, shift):
    """Find payments by their M-PESA code (the full code or its last 4+ characters). If this PC does not hold it yet,
    ask the online server once, then look again. Only payments Safaricom confirmed can ever be found."""
    from django.utils import timezone
    code = request.GET.get("code", "")
    txns = mpesa_services.find_by_code(request.user, code)
    pull_error = ""
    if not txns and relay.enabled():
        try:
            relay.pull_for_till(request.user, hours=72, max_pages=5, throttle=False)
        except relay.RelayError as exc:
            pull_error = str(exc)
        txns = mpesa_services.find_by_code(request.user, code)
    try:
        total = mpesa_services._cart_total(request.user, shift)[1]
    except services.SaleError:
        total = None
    T = mpesa_services.MpesaTransaction
    stamp = lambda t: timezone.localtime(t.created_at).strftime("%d %b %H:%M")
    return JsonResponse({
        "ok": True, "code": mpesa_services.clean_code(code), "pull_error": pull_error, "relay": relay.enabled(),
        "payments": [_mpesa_row(t, total) for t in txns if t.status == T.UNMATCHED],
        "used": [{"receipt": t.trans_id, "amount": str(t.amount), "sale": t.sale.number if t.sale_id else "",
                  "time": stamp(t)} for t in txns if t.status == T.MATCHED],
        "set_aside": [{"receipt": t.trans_id, "amount": str(t.amount), "time": stamp(t)} for t in txns if t.status == T.IGNORED],
    })


@login_required_json
@post_json
@_guard
def mpesa_stk_start(request, data, shift):
    stk = mpesa_services.start_stk(request.user, shift, data.get("phone"), amount=data.get("amount"))
    return JsonResponse({"ok": True, "stk_id": stk.pk, "status": stk.status})


@require_GET
@login_required_json
@_guard
def mpesa_stk_status(request, stk_id, shift):
    stk = mpesa_services.stk_status(request.user, shift, stk_id)
    return JsonResponse({"ok": True, "status": stk.status, "message": stk.result_desc,
                         "transaction_id": stk.transaction_id,
                         "amount": str(stk.transaction.amount) if stk.transaction_id else None,
                         "receipt": stk.transaction.trans_id if stk.transaction_id else ""})


@login_required_json
@post_json
@_guard
def checkout_mpesa(request, data, shift):
    try:
        transaction_id = int(data.get("transaction_id"))
    except (TypeError, ValueError):
        return bad("Choose a payment first.")
    sale = mpesa_services.checkout_mpesa(request.user, shift, transaction_id,
                                         approval_token=data.get("approval_token"))
    drawer = _queue_drawer_kick_if_needed(sale, request.user)
    sub = etims.submit(sale.pk)
    etims.submit_pending(3)
    return JsonResponse({"ok": True, "sale_id": sale.pk, "number": sale.number, "total": str(sale.total),
                         "change": "0.00", "customer": sale.customer_name,
                         "reference": sale.payments.first().reference, "cart": cart_payload(None),
                         "drawer_job_id": drawer.get("print_job_id"), "drawer_status": drawer.get("print_status"),
                         "drawer_note": drawer.get("note", ""),
                         "etims": sub.status if sub else None, "etims_note": sub.last_error if sub else ""})


@login_required_json
@post_json
@_guard
def checkout_any(request, data, shift):
    """One checkout for every way of paying: cash only, M-PESA only, or M-PESA payments plus cash.
    Body: {"mpesa_ids": [..], "cash_tendered": "1000"}. Either part may be left out."""
    raw_ids = data.get("mpesa_ids") or []
    try:
        if not isinstance(raw_ids, list):
            raise TypeError
        ids = [int(i) for i in raw_ids]
    except (TypeError, ValueError):
        return bad("Choose the M-PESA payments again.")
    sale, plan = mpesa_services.checkout_split(request.user, shift, ids, data.get("cash_tendered"),
                                               approval_token=data.get("approval_token"))
    drawer = _queue_drawer_kick_if_needed(sale, request.user)
    sub = etims.submit(sale.pk)
    etims.submit_pending(3)
    return JsonResponse({"ok": True, "sale_id": sale.pk, "number": sale.number, "total": str(sale.total),
                         "mpesa": str(plan["mpesa_total"]), "cash": str(plan["cash_due"]),
                         "tendered": str(plan["tendered"]), "change": str(plan["change"]),
                         "customer": sale.customer_name,
                         "references": [p.reference for p in sale.payments.all() if p.reference],
                         "cart": cart_payload(None),
                         "drawer_job_id": drawer.get("print_job_id"), "drawer_status": drawer.get("print_status"),
                         "drawer_note": drawer.get("note", ""),
                         "etims": sub.status if sub else None, "etims_note": sub.last_error if sub else ""})


# --- Phase 4B: refunds ---------------------------------------------------------------------------

def _refund_reply(refund, user, **extra):
    return JsonResponse({"ok": True, "refund": refunds.refund_json(refund, user), **extra})


@require_GET
@login_required_json
@_guard
def refund_find(request, shift):
    sale = refunds.find_sale(request.user, request.GET.get("q"))
    return JsonResponse({"ok": True, "sale": {"id": sale.pk, "number": sale.number, "total": str(sale.total),
                                              "customer": sale.customer_name, "till": sale.till.name,
                                              "date": sale.completed_at.isoformat()},
                         "lines": refunds.sale_lines(sale)})


@login_required_json
@post_json
@_guard
def refund_request(request, data, shift):
    lines = data.get("lines")
    if not isinstance(lines, list):
        return bad("Choose what to refund.")
    if not isinstance(data.get("request_key"), str) or not data["request_key"].strip():
        return bad("This refund request is not valid. Reopen the refund form and try again.")
    refund = refunds.request_refund(request.user, shift, data.get("sale_id"), lines, data.get("reason"),
                                    data.get("method"), restock=bool(data.get("restock", True)),
                                    request_key=data["request_key"])
    return _refund_reply(refunds_reload(refund.pk), request.user)


def refunds_reload(pk):
    from .models import Refund
    return Refund.objects.select_related("sale", "requested_by").prefetch_related("items").get(pk=pk)


@require_GET
@login_required_json
@_guard
def refund_list(request, shift):
    rows = [refunds.refund_json(r, request.user) for r in refunds.visible_refunds(request.user, shift)]
    return JsonResponse({"ok": True, "refunds": rows})


@login_required_json
@post_json
@_guard
def refund_approve(request, refund_id, data, shift):
    refund = refunds.approve_refund(request.user, refund_id, approval_token=data.get("approval_token"),
                                    restock=data.get("restock") if isinstance(data.get("restock"), dict) else None)
    note = etims.submit_credit_note(refund.pk)          # never holds the refund up: offline just means "pending"
    etims.submit_pending(3)
    return _refund_reply(refunds_reload(refund.pk), request.user,
                         etims=note.status if note else None, etims_note=note.last_error if note else "")


@login_required_json
@post_json
@_guard
def refund_reject(request, refund_id, data, shift):
    refund = refunds.reject_refund(request.user, refund_id, data.get("reason"))
    return _refund_reply(refunds_reload(refund.pk), request.user)


@login_required_json
@post_json
@_guard
def refund_cancel(request, refund_id, data, shift):
    refund = refunds.cancel_refund(request.user, refund_id)
    return _refund_reply(refunds_reload(refund.pk), request.user)


@login_required_json
@post_json
@_guard
def refund_pay_cash(request, refund_id, data, shift):
    refund = refunds.pay_cash(request.user, shift, refund_id)
    return _refund_reply(refunds_reload(refund.pk), request.user)


@login_required_json
@post_json
@_guard
def refund_mpesa_paid(request, refund_id, data, shift):
    refund = refunds.mark_mpesa_paid(request.user, refund_id, data.get("reference"))
    return _refund_reply(refunds_reload(refund.pk), request.user)


@login_required_json
@post_json
@_guard
def refund_receipt(request, refund_id, data, shift):
    refund, duplicate = refunds.mark_printed(request.user, refund_id)
    info = refunds.build_receipt(refund, duplicate=duplicate)
    qr = (info.get("etims") or {}).get("qr_text") or ""
    lines = refunds.format_receipt(info)
    qr_svg = barcodes.qr_svg(qr) if qr else ""
    response = {"ok": True, "lines": lines, "paper_mm": info["paper_mm"],
                "qr_svg": qr_svg, "duplicate": duplicate}
    response.update(_queue_receipt_if_needed(
        request,
        refund.sale,
        request.user,
        {"lines": lines, "paper_mm": info["paper_mm"], "qr_svg": qr_svg, "document": "refund"},
        duplicate,
    ))
    result = JsonResponse(response)
    result["Cache-Control"] = "no-store"
    return result


@login_required_json
@post_json
@_guard
def shift_close(request, data, shift):
    """Cash-up: {"counted": "12500.00", "note": "..."}. Final. The screen then returns to the POS login."""
    closed, summary = cashup.close_shift(request.user, shift, data.get("counted"), data.get("note"))
    request.session.pop("pos_till", None)
    return JsonResponse({"ok": True, "expected": str(closed.expected_cash), "counted": str(closed.counted_cash),
                         "variance": str(closed.variance), "summary": summary})
