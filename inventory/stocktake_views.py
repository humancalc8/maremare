"""Stocktake screens and AI-assisted physical counting."""
import base64
import json
import re
from decimal import Decimal, InvalidOperation

import requests
from django.conf import settings
from django.contrib import messages
from django.core.files.images import get_image_dimensions
from django.db import IntegrityError, transaction
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from catalog import codes as catalog_codes
from catalog.models import Category, Product, ProductCode
from catalog.services import next_sku
from core.decorators import perm_required
from core.http import client_ip
from inventory import movement_rules as mr, services as stock_services
from .models import StocktakeCount, StocktakeSession
from . import stocktake_services as st


def _session_or_404(pk):
    return get_object_or_404(StocktakeSession.objects.select_related("created_by", "approved_by"), pk=pk)


@perm_required("stocktake.manage", "stocktake.count")
def stocktake_overview(request):
    if request.method == "POST":
        if not request.user.can("stocktake.manage"):
            return render(request, "core/forbidden.html", status=403)
        category_id = request.POST.get("category") or None
        category = get_object_or_404(Category, pk=category_id, active=True) if category_id else None
        try:
            session = st.create_session(
                request.user, name=request.POST.get("name", ""),
                category=category, notes=request.POST.get("notes", ""),
            )
        except st.StocktakeError as exc:
            messages.error(request, str(exc))
        else:
            messages.success(request, "Stocktake session created. Staff can now count the products.")
            return redirect("stocktake-detail", pk=session.pk)

    sessions = StocktakeSession.objects.select_related("created_by", "approved_by").all()[:50]
    return render(request, "inventory/stocktake_overview.html", {
        "sessions": sessions,
        "categories": Category.objects.filter(active=True),
        "can_manage": request.user.can("stocktake.manage"),
    })


@perm_required("stocktake.manage", "stocktake.count")
def stocktake_detail(request, pk):
    session = _session_or_404(pk)
    if request.method == "POST":
        action = request.POST.get("action")
        try:
            if action == "quick_count":
                match = re.fullmatch(r"\s*(\d+)\s*\*\s*([A-Za-z0-9._-]{2,40})\s*", request.POST.get("quick_count", ""))
                if not match:
                    raise st.StocktakeError("Enter quantity*code, for example 12*PLA.")
                qty, code = int(match.group(1)), catalog_codes.normalize(match.group(2))
                code_row = ProductCode.objects.select_related("product").filter(
                    code=code, packaging__isnull=True, product__active=True
                ).first()
                if not code_row:
                    raise st.StocktakeError(f"Product code {code} was not found.")
                count_row = get_object_or_404(StocktakeCount, session=session, product=code_row.product)
                st.submit_count(count_id=count_row.pk, user=request.user, quantity=qty, ip=client_ip(request))
                messages.success(request, f"Count saved for {code_row.product.name}.")
            elif action == "approve":
                st.approve_session(session_id=session.pk, user=request.user, ip=client_ip(request))
                messages.success(request, "Stocktake approved. Inventory adjustments have been posted.")
            elif action == "recount":
                st.request_recount(
                    count_id=request.POST.get("count_id"), user=request.user,
                    reason=request.POST.get("reason", ""),
                )
                messages.success(request, "Recount requested. The product is back in the counting queue.")
            else:
                raise st.StocktakeError("Unknown stocktake action.")
        except (st.StocktakeError, ValueError) as exc:
            messages.error(request, str(exc))
        return redirect("stocktake-detail", pk=session.pk)

    counts = session.counts.select_related("product", "counted_by", "recounted_by").all()
    q = request.GET.get("q", "").strip()
    if q:
        counts = counts.filter(product__name__icontains=q)
    return render(request, "inventory/stocktake_detail.html", {
        "session": session, "counts": counts, "q": q,
        "can_manage": request.user.can("stocktake.manage"),
        "remaining": session.counts.filter(counted_at__isnull=True).count(),
        "recounts": session.counts.filter(recount_required=True).count(),
        "completed": session.counts.filter(counted_at__isnull=False).count(),
        "total": session.counts.count(),
    })


@perm_required("stocktake.count")
@require_POST
def stocktake_submit_count(request, pk, count_id):
    session = _session_or_404(pk)
    count = get_object_or_404(StocktakeCount, pk=count_id, session=session)
    photo = request.FILES.get("photo")
    if photo:
        if photo.size > 5 * 1024 * 1024 or photo.content_type not in ("image/jpeg", "image/png", "image/webp"):
            messages.error(request, "Use a JPG, PNG or WEBP photo no larger than 5 MB.")
            return redirect("stocktake-detail", pk=session.pk)
        try:
            width, height = get_image_dimensions(photo)
            photo.seek(0)
            if not width or not height:
                raise ValueError
        except Exception:
            messages.error(request, "The uploaded file is not a valid image.")
            return redirect("stocktake-detail", pk=session.pk)
    try:
        st.submit_count(
            count_id=count.pk, user=request.user, quantity=request.POST.get("quantity"),
            photo=photo, ai_estimate=request.POST.get("ai_estimate"),
            ip=client_ip(request),
        )
    except (st.StocktakeError, ValueError) as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, f"Count saved for {count.product.name}.")
    return redirect("stocktake-detail", pk=session.pk)


@perm_required("stocktake.count")
@require_POST
def stocktake_ai_count(request, pk, count_id):
    """Ask Groq Vision for a proposed count. It never changes inventory or submits the count."""
    count = get_object_or_404(
        StocktakeCount.objects.select_related("session", "product"),
        pk=count_id, session_id=pk,
    )
    if count.session.status != StocktakeSession.COUNTING:
        return JsonResponse({"ok": False, "error": "This stocktake is not accepting counts."}, status=400)
    if count.counted_at and not count.recount_required:
        return JsonResponse({"ok": False, "error": "This product has already been counted."}, status=400)
    photos = request.FILES.getlist("photos") or request.FILES.getlist("photo")
    if not photos:
        return JsonResponse({"ok": False, "error": "Take or select at least one photo first."}, status=400)
    if len(photos) > 4:
        return JsonResponse({"ok": False, "error": "Upload no more than four photos per AI count."}, status=400)
    image_parts = []
    total_bytes = 0
    for photo in photos:
        if photo.size > 5 * 1024 * 1024:
            return JsonResponse({"ok": False, "error": "Each photo must be 5 MB or smaller."}, status=400)
        if photo.content_type not in ("image/jpeg", "image/png", "image/webp"):
            return JsonResponse({"ok": False, "error": "Use JPG, PNG or WEBP photos."}, status=400)
        try:
            width, height = get_image_dimensions(photo)
            photo.seek(0)
            if not width or not height:
                raise ValueError
            image_bytes = photo.read()
            photo.seek(0)
        except Exception:
            return JsonResponse({"ok": False, "error": "One of the uploaded files is not a valid image."}, status=400)
        total_bytes += len(image_bytes)
        if total_bytes > 20 * 1024 * 1024:
            return JsonResponse({"ok": False, "error": "Combined photo size must not exceed 20 MB."}, status=400)
        image_data = base64.b64encode(image_bytes).decode("ascii")
        image_parts.append({"type": "image_url", "image_url": {"url": f"data:{photo.content_type};base64,{image_data}"}})

    api_key = getattr(settings, "GROQ_API_KEY", "")
    if not api_key:
        return JsonResponse({"ok": False, "error": "GROQ_API_KEY is not configured in the private .env file."}, status=503)

    model = getattr(settings, "GROQ_VISION_MODEL", "qwen/qwen3.8-27b")
    prompt = (
        "You are assisting a retail stock counter. Count only the clearly visible individual items "
        f"that match this product: {count.product.name}. The photos may show different views of the same stock; "
        "combine them into one count and do not double-count items appearing in more than one view. "
        "Do not estimate hidden items, stock behind other objects, or items outside the photos. "
        "If items overlap, give your best conservative count "
        "and lower confidence. Return only JSON with keys count (integer or null), confidence "
        "(low, medium, high), and note (short explanation). This is only a suggested count; never "
        "claim certainty. If the product cannot be identified, set count to null."
    )
    try:
        response = requests.post(
            "https://api.groq.com/openai/v1/chat/completions",
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            json={
                "model": model, "temperature": 0, "max_completion_tokens": 180,
                "response_format": {"type": "json_object"},
                "messages": [{"role": "user", "content": [
                    {"type": "text", "text": prompt},
                    *image_parts,
                ]}],
            },
            timeout=45,
        )
        response.raise_for_status()
        raw = response.json()["choices"][0]["message"]["content"]
        result = json.loads(raw)
        estimate = result.get("count")
        if isinstance(estimate, str) and estimate.strip().isdigit():
            estimate = int(estimate.strip())
        if estimate is None or isinstance(estimate, bool) or not isinstance(estimate, int) or not 0 <= estimate <= 2_000_000_000:
            return JsonResponse({"ok": False, "error": "AI could not reliably identify this product. Count it manually."}, status=422)
        return JsonResponse({
            "ok": True, "estimate": estimate,
            "confidence": str(result.get("confidence") or "low")[:20],
            "note": str(result.get("note") or "Check the photo and confirm the count.")[:250],
        })
    except requests.RequestException:
        return JsonResponse({"ok": False, "error": "Groq could not process the photo. Try again or count manually."}, status=502)
    except (KeyError, ValueError, TypeError):
        return JsonResponse({"ok": False, "error": "AI returned an unreadable result. Please count manually."}, status=502)


@perm_required("stocktake.manage")
def stocktake_quick_product(request):
    """Manager creates a non-barcoded item with a unique three-letter till alias."""
    if not (request.user.can("products.manage") and request.user.can("products.change_cost")):
        return render(request, "core/forbidden.html", status=403)
    if request.method == "POST":
        name = " ".join(request.POST.get("name", "").split())[:160]
        alias = catalog_codes.normalize(request.POST.get("code", ""))
        category_id = request.POST.get("category") or None
        try:
            buying = Decimal(request.POST.get("buying_cost", ""))
            selling = Decimal(request.POST.get("selling_price", ""))
            opening = int(request.POST.get("quantity", "0"))
            if not name:
                raise ValueError("Enter the product name.")
            if not re.fullmatch(r"[A-Z]{3}", alias):
                raise ValueError("The till code must be exactly three letters, for example PLA.")
            if ProductCode.objects.filter(code=alias).exists():
                raise ValueError(f"The code {alias} is already in use. Choose another unique three-letter code.")
            if (not buying.is_finite() or buying < 0 or buying > Decimal("99999999.9999")
                    or not selling.is_finite() or selling <= 0 or selling > Decimal("9999999999.99")):
                raise ValueError("Enter valid buying and selling prices within the supported range.")
            if opening < 0 or opening > 2_000_000_000:
                raise ValueError("Enter a valid opening quantity.")
        except (InvalidOperation, TypeError, ValueError) as exc:
            messages.error(request, str(exc) or "Check the product details.")
        else:
            category = get_object_or_404(Category, pk=category_id) if category_id else None
            image = request.FILES.get("image")
            if image and image.size > 5 * 1024 * 1024:
                messages.error(request, "Product image must be 5 MB or smaller.")
            elif image and image.content_type not in ("image/jpeg", "image/png", "image/webp"):
                messages.error(request, "Use a JPG, PNG or WEBP product photo.")
            else:
                try:
                    if image:
                        width, height = get_image_dimensions(image)
                        image.seek(0)
                        if not width or not height:
                            raise ValueError
                    with transaction.atomic():
                        product = Product.objects.create(
                            name=name, sku=next_sku(), base_unit="piece", category=category,
                            buying_cost=buying, avg_cost=buying, selling_price=selling,
                            active=True, image=image or "",
                        )
                        ProductCode.objects.create(
                            product=product, code=alias, kind=ProductCode.KIND_MANUAL, created_by=request.user,
                        )
                        ProductCode.objects.create(
                            product=product, code=product.sku, kind=ProductCode.KIND_SKU, created_by=request.user,
                        )
                        if opening:
                            stock_services.post_movement(
                                product_id=product.pk, movement_type=mr.OPENING, quantity=opening,
                                user=request.user, unit_cost=buying, reference="QUICK-ITEM",
                                reason="New unbarcoded product opening count",
                            )
                        for active_session in StocktakeSession.objects.select_for_update().filter(
                            status=StocktakeSession.COUNTING
                        ):
                            StocktakeCount.objects.get_or_create(
                                session=active_session, product=product, defaults={"snapshot_qty": 0}
                            )
                except IntegrityError:
                    messages.error(request, f"The code {alias} or generated SKU is already in use. Choose another code and try again.")
                except (OSError, ValueError):
                    messages.error(request, "The product photo is not a valid image.")
                else:
                    messages.success(request, f"{name} created. Cashiers can sell it using quantity*{alias}.")
                    return redirect("stocktake-quick-product")
    return render(request, "inventory/stocktake_quick_product.html", {
        "categories": Category.objects.filter(active=True),
    })
