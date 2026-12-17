
import json
import secrets
from datetime import timedelta

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, transaction
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods, require_POST

from tills.models import Till

from . import audit, receipt_agent
from .models import (
    ReceiptAgentDevice,
    ReceiptAgentDeviceTill,
    ReceiptAgentPairingCode,
)


PAIRING_CODE_TTL = timedelta(minutes=30)
PAIRING_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
MAX_PRINTERS = 40


def _require_manager(request):
    if not request.user.is_authenticated:
        return redirect("/app/manager/")
    if not request.user.is_manager:
        raise PermissionDenied
    return None


def _new_pairing_code():
    return "".join(
        secrets.choice(PAIRING_ALPHABET) for _ in range(12)
    )


def clean_printer_names(value):
    if not isinstance(value, list) or len(value) > MAX_PRINTERS:
        raise ValueError("Printer list must contain no more than 40 names.")

    names = []

    for item in value:
        if not isinstance(item, str):
            raise ValueError("Printer names must be text.")

        name = item.strip()

        if not name or len(name) > 120:
            raise ValueError(
                "Each printer name must be between 1 and 120 characters."
            )

        if name not in names:
            names.append(name)

    return names


@login_required(login_url="/app/manager/")
@require_http_methods(["GET", "POST"])
def receipt_devices(request):
    denied = _require_manager(request)

    if denied:
        return denied

    pairing_code = ""
    pairing_expires_at = None
    phone_pairing_code = ""
    phone_pairing_url = ""
    error = ""

    if request.method == "POST":
        action = request.POST.get("action")

        # Existing Windows printer-host pairing.
        if action == "generate_pairing_code":
            raw_code = _new_pairing_code()
            expires_at = timezone.now() + PAIRING_CODE_TTL

            with transaction.atomic():
                ReceiptAgentPairingCode.objects.filter(
                    used_at__isnull=True
                ).update(expires_at=timezone.now())

                ReceiptAgentPairingCode.objects.create(
                    code_hash=receipt_agent.pairing_code_hash(raw_code),
                    created_by=request.user,
                    expires_at=expires_at,
                )

            pairing_code = raw_code
            pairing_expires_at = expires_at

        # Separate phone pairing.
        elif action == "generate_phone_pairing_code":
            raw_code = _new_pairing_code()
            expires_at = timezone.now() + PAIRING_CODE_TTL

            with transaction.atomic():
                ReceiptAgentPairingCode.objects.filter(
                    used_at__isnull=True
                ).update(expires_at=timezone.now())

                ReceiptAgentPairingCode.objects.create(
                    code_hash=receipt_agent.pairing_code_hash(raw_code),
                    created_by=request.user,
                    expires_at=expires_at,
                )

            phone_pairing_code = raw_code
            phone_pairing_url = request.build_absolute_uri(
                "/phone/connect/?code=" + raw_code
            )
            pairing_expires_at = expires_at

        # Existing device settings.
        elif action == "save_device":
            try:
                device_id = int(request.POST.get("device_id", ""))
            except (TypeError, ValueError):
                raise Http404

            device = get_object_or_404(
                ReceiptAgentDevice,
                pk=device_id,
            )

            printer_type = request.POST.get("printer_type", "")
            printer_name = request.POST.get("printer_name", "").strip()
            scanner_mode = request.POST.get("scanner_mode", "")

            try:
                selected_till_ids = {
                    int(value)
                    for value in request.POST.getlist("tills")
                    if value.strip()
                }
            except ValueError:
                selected_till_ids = set()
                error = "Choose valid tills."

            selected_tills = list(
                Till.objects.filter(
                    pk__in=selected_till_ids
                ).order_by("number")
            )

            if printer_type not in dict(ReceiptAgentDevice.PRINTER_TYPES):
                error = "Choose a valid printer type."

            elif scanner_mode not in dict(ReceiptAgentDevice.SCANNER_MODES):
                error = "Choose a valid scanner setting."

            elif (
                printer_name
                and printer_name not in device.available_printers
            ):
                error = (
                    "Choose a printer reported by this device, then refresh "
                    "the page if its printers changed."
                )

            elif (
                printer_type == ReceiptAgentDevice.PRINTER_RECEIPT
                and not printer_name
            ):
                error = (
                    "Choose a receipt printer before enabling "
                    "receipt-agent printing."
                )

            elif len(selected_tills) != len(selected_till_ids):
                error = "Choose valid tills."

            if not error:
                try:
                    with transaction.atomic():
                        conflict = ReceiptAgentDeviceTill.objects.filter(
                            till_id__in=selected_till_ids,
                        ).exclude(device_id=device.pk).exists()

                        if conflict:
                            error = (
                                "Each till can be assigned to only one "
                                "connected device."
                            )
                        else:
                            device.tills.set(selected_tills)
                            device.printer_type = printer_type
                            device.printer_name = printer_name
                            device.scanner_mode = scanner_mode

                            device.save(update_fields=[
                                "printer_type",
                                "printer_name",
                                "scanner_mode",
                                "updated_at",
                            ])

                            audit.record(
                                "settings.receipt_device_changed",
                                actor=request.user,
                                object_type="receipt_agent_device",
                                object_ref=str(device.pk),
                                new={
                                    "device_name": device.name,
                                    "tills": [
                                        till.number
                                        for till in selected_tills
                                    ],
                                    "printer_type": printer_type,
                                    "printer_name": printer_name,
                                    "scanner_mode": scanner_mode,
                                },
                            )

                except IntegrityError:
                    error = (
                        "Each till can be assigned to only one "
                        "connected device."
                    )

                if not error:
                    return redirect("receipt-devices")

        # Existing offline device removal.
        elif action == "delete_device":
            try:
                device_id = int(request.POST.get("device_id", ""))
            except (TypeError, ValueError):
                raise Http404

            with transaction.atomic():
                device = get_object_or_404(
                    ReceiptAgentDevice.objects.select_for_update(),
                    pk=device_id,
                )

                if receipt_agent.device_is_online(device):
                    error = (
                        "This device checked in recently. "
                        "Refresh the page before removing it."
                    )
                else:
                    audit.record(
                        "settings.receipt_device_removed",
                        actor=request.user,
                        object_type="receipt_agent_device",
                        object_ref=str(device.pk),
                        previous={
                            "device_name": device.name,
                            "tills": list(
                                device.tills.values_list(
                                    "number",
                                    flat=True,
                                )
                            ),
                            "printer_type": device.printer_type,
                            "printer_name": device.printer_name,
                            "scanner_mode": device.scanner_mode,
                            "active": device.active,
                            "last_seen": (
                                device.last_seen.isoformat()
                                if device.last_seen else None
                            ),
                        },
                    )

                    device.delete()
                    return redirect("receipt-devices")

        else:
            error = "Choose a valid device action."

    now = timezone.now()

    devices = list(
        ReceiptAgentDevice.objects.prefetch_related("tills").all()
    )

    for device in devices:
        device.is_online = receipt_agent.device_is_online(
            device,
            now=now,
        )

        device.assigned_till_ids = {
            till.pk for till in device.tills.all()
        }

    response = render(
        request,
        "core/receipt_devices.html",
        {
            "devices": devices,
            "tills": Till.objects.order_by("number"),
            "printer_types": ReceiptAgentDevice.PRINTER_TYPES,
            "scanner_modes": ReceiptAgentDevice.SCANNER_MODES,
            "pairing_code": pairing_code,
            "pairing_expires_at": pairing_expires_at,
            "phone_pairing_code": phone_pairing_code,
            "phone_pairing_url": phone_pairing_url,
            "error": error,
            "device_online_minutes": int(
                receipt_agent.DEVICE_ONLINE_WINDOW.total_seconds() // 60
            ),
        },
    )

    response["Cache-Control"] = "no-store"
    return response


@csrf_exempt
@require_POST
def receipt_agent_pair(request):
    if not request.is_secure():
        return JsonResponse({
            "ok": False,
            "error": "Device pairing requires HTTPS.",
        }, status=400)

    try:
        data = json.loads(request.body.decode("utf-8") or "{}")
    except (ValueError, UnicodeDecodeError):
        return JsonResponse({
            "ok": False,
            "error": "Invalid JSON.",
        }, status=400)

    if not isinstance(data, dict):
        return JsonResponse({
            "ok": False,
            "error": "Invalid pairing details.",
        }, status=400)

    code = data.get("pairing_code")
    name = data.get("name")
    printer_name = data.get("printer_name", "")

    printer_type = data.get(
        "printer_type",
        ReceiptAgentDevice.PRINTER_RECEIPT,
    )

    scanner_mode = data.get(
        "scanner_mode",
        ReceiptAgentDevice.SCANNER_USB_CAMERA,
    )

    if (
        not isinstance(code, str)
        or not code.strip()
        or len(code.strip()) > 32
    ):
        return JsonResponse({
            "ok": False,
            "error": "Enter a valid pairing code.",
        }, status=400)

    if (
        not isinstance(name, str)
        or not name.strip()
        or len(name.strip()) > 120
    ):
        return JsonResponse({
            "ok": False,
            "error": "Enter a valid device name.",
        }, status=400)

    if (
        not isinstance(printer_name, str)
        or len(printer_name.strip()) > 120
    ):
        return JsonResponse({
            "ok": False,
            "error": "Enter a valid printer name.",
        }, status=400)

    if printer_type not in dict(ReceiptAgentDevice.PRINTER_TYPES):
        return JsonResponse({
            "ok": False,
            "error": "Choose a valid printer type.",
        }, status=400)

    if scanner_mode not in dict(ReceiptAgentDevice.SCANNER_MODES):
        return JsonResponse({
            "ok": False,
            "error": "Choose a valid scanner setting.",
        }, status=400)

    try:
        printers = clean_printer_names(data.get("printers", []))
    except ValueError as exc:
        return JsonResponse({
            "ok": False,
            "error": str(exc),
        }, status=400)

    printer_name = printer_name.strip()

    if printer_name and printer_name not in printers:
        return JsonResponse({
            "ok": False,
            "error": "The selected printer is not installed on this device.",
        }, status=400)

    token = secrets.token_urlsafe(32)

    with transaction.atomic():
        pairing = (
            ReceiptAgentPairingCode.objects.select_for_update()
            .filter(
                code_hash=receipt_agent.pairing_code_hash(code.strip()),
                used_at__isnull=True,
                expires_at__gt=timezone.now(),
            )
            .first()
        )

        if pairing is None:
            return JsonResponse({
                "ok": False,
                "error": (
                    "Pairing code is invalid, expired, or already used."
                ),
            }, status=401)

        device = ReceiptAgentDevice.objects.create(
            name=name.strip(),
            token_hash=receipt_agent.token_hash(token),
            available_printers=printers,
            printer_type=printer_type,
            printer_name=printer_name,
            scanner_mode=scanner_mode,
            last_seen=timezone.now(),
        )

        pairing.used_at = timezone.now()
        pairing.save(update_fields=["used_at"])

    response = JsonResponse({
        "ok": True,
        "device_id": device.pk,
        "token": token,
    })

    response["Cache-Control"] = "no-store"
    return response


def phone_connect(request):
    """Display the secure phone pairing and device-mode page."""
    pairing_code = str(
        request.GET.get("code", "")
    ).strip().upper()

    if (
        len(pairing_code) != 12
        or any(char not in PAIRING_ALPHABET for char in pairing_code)
    ):
        pairing_code = ""

    response = render(
        request,
        "core/phone_connect.html",
        {
            "pairing_code": pairing_code,
        },
    )

    response["Cache-Control"] = "no-store"
    return response


@csrf_exempt
@require_POST
def phone_scanner_scan(request):
    """
    Receive one barcode from an authenticated phone scanner.

    The phone sends only the barcode. Product identity, price, stock,
    cashier and till are resolved by the server.
    """
    if not request.is_secure():
        return JsonResponse({
            "ok": False,
            "error": "Phone scanning requires HTTPS.",
        }, status=400)

    device = receipt_agent.device_for_request(request)

    if device is None:
        return JsonResponse({
            "ok": False,
            "error": "Phone authentication failed. Pair this phone again.",
        }, status=401)

    if device.scanner_mode not in (
        ReceiptAgentDevice.SCANNER_CAMERA_ONLY,
        ReceiptAgentDevice.SCANNER_USB_CAMERA,
    ):
        return JsonResponse({
            "ok": False,
            "error": "Camera scanning is not enabled for this device.",
        }, status=403)

    try:
        data = json.loads(request.body.decode("utf-8") or "{}")
    except (ValueError, UnicodeDecodeError):
        return JsonResponse({
            "ok": False,
            "error": "Invalid scan request.",
        }, status=400)

    if not isinstance(data, dict):
        return JsonResponse({
            "ok": False,
            "error": "Invalid scan details.",
        }, status=400)

    barcode = data.get("barcode", data.get("code", ""))

    if not isinstance(barcode, str):
        return JsonResponse({
            "ok": False,
            "error": "Invalid barcode.",
        }, status=400)

    barcode = barcode.strip()

    if not barcode or len(barcode) > 100:
        return JsonResponse({
            "ok": False,
            "error": "Scan a valid barcode.",
        }, status=400)

    assigned_tills = list(device.tills.all())

    if len(assigned_tills) != 1:
        return JsonResponse({
            "ok": False,
            "error": (
                "Assign this phone to exactly one till "
                "in the device settings."
            ),
        }, status=409)

    till = assigned_tills[0]

    if not till.active:
        return JsonResponse({
            "ok": False,
            "error": "The assigned till is inactive.",
        }, status=409)

    from tills.models import CashierShift
    from sales import services as sales_services

    shift = (
        CashierShift.objects.select_related("cashier", "till")
        .filter(
            till=till,
            closed_at__isnull=True,
        )
        .first()
    )

    if shift is None:
        return JsonResponse({
            "ok": False,
            "error": "There is no open cashier shift on this till.",
        }, status=409)

    if shift.locked_at is not None:
        return JsonResponse({
            "ok": False,
            "error": (
                "This till is locked. The cashier must sign in again."
            ),
        }, status=409)

    try:
        sale, line = sales_services.add_item(
            shift.cashier,
            shift,
            code=barcode,
            quantity=1,
        )

    except sales_services.NotAllowed as exc:
        return JsonResponse({
            "ok": False,
            "error": str(exc),
        }, status=403)

    except sales_services.SaleError as exc:
        return JsonResponse({
            "ok": False,
            "error": str(exc),
        }, status=400)

    device.last_seen = timezone.now()
    device.save(update_fields=["last_seen", "updated_at"])

    response = JsonResponse({
        "ok": True,
        "message": f"Added {line.product_name}.",
        "item": {
            "name": line.product_name,
            "quantity": str(line.quantity),
            "line_total": str(line.line_total),
        },
        "cart_total": str(sale.total),
        "till": till.number,
        "cashier": shift.cashier.get_username(),
    })

    response["Cache-Control"] = "no-store"
    return response
