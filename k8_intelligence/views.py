import json
import re

from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.shortcuts import render
from django.views.decorators.http import require_POST
from django.views.decorators.csrf import ensure_csrf_cookie

from core import audit
from core.http import client_ip
from core.models import ShopSettings
from .services import (
    REFUSAL, is_managerial_user, is_obviously_managerial_question,
    report_for, ask_groq, cashier_reply, format_report, resolve_follow_up, is_shop_name_question,
)


@login_required
@ensure_csrf_cookie
def chat_page(request):
    is_managerial = is_managerial_user(request.user)
    try:
        shop_name = ShopSettings.load().shop_name
    except Exception:
        shop_name = "K8 Systems"
    return render(request, "k8_intelligence/chat.html", {
        "is_managerial": is_managerial,
        "display_name": request.user.display_name if hasattr(request.user, "display_name") else request.user.get_username(),
        "shop_name": shop_name,
    })


@login_required
@require_POST
def chat_api(request):
    try:
        payload = json.loads(request.body.decode("utf-8") or "{}")
    except (ValueError, UnicodeDecodeError):
        return JsonResponse({"ok": False, "answer": "I could not read that message. Please try again."}, status=400)
    if not isinstance(payload, dict):
        return JsonResponse({"ok": False, "answer": "Please send a valid message."}, status=400)

    question = payload.get("question", "")
    if not isinstance(question, str) or not question.strip() or len(question) > 2000:
        return JsonResponse({"ok": False, "answer": "Please enter a question of up to 2,000 characters."}, status=400)
    question = question.strip()
    history = payload.get("history", [])
    try:
        stock_offset = max(0, min(int(payload.get("stock_offset", 0)), 50000))
    except (TypeError, ValueError):
        stock_offset = 0

    # A shop name is public shop identity, not a managerial report. Answer it for either dashboard.
    if is_shop_name_question(question):
        try:
            shop_name = ShopSettings.load().shop_name
        except Exception:
            shop_name = "not configured"
        answer = f"The shop's name is {shop_name}."
        return JsonResponse({"ok": True, "answer": answer})

    if not is_managerial_user(request.user):
        answer = cashier_reply(question, history=history)
        if answer == REFUSAL or (answer is None and is_obviously_managerial_question(question)):
            try:
                audit.record(
                    "intelligence.cashier_restricted", actor=request.user,
                    object_type="K8 Intelligence",
                    reason="Cashier attempted to access managerial information", ip=client_ip(request),
                )
            except Exception:
                pass
            return JsonResponse({"ok": True, "answer": REFUSAL})
        if not answer:
            # If the AI endpoint is unavailable, a greeting stays friendly and permitted POS help stays useful.
            if re.search(r"\b(hi|hello|hey|habari|good morning|good afternoon|good evening)\b", question, re.I):
                answer = "Hello! I'm K8 Intelligence. How can I help you with your POS work today?"
            else:
                answer = ("I can help with permitted POS operations, including scanning products, searching the catalogue, "
                          "holding or retrieving a sale, taking an authorized payment and printing receipts.")
        return JsonResponse({"ok": True, "answer": answer})

    effective_question = resolve_follow_up(question, history)
    try:
        report = report_for(effective_question, request.user, stock_offset=stock_offset)
    except (ValueError, TypeError):
        return JsonResponse({"ok": True, "answer": "Please check the date range and try again."})

    if report.get("error"):
        answer = report["error"]
    else:
        ai_question = question
        if effective_question.casefold() != question.casefold():
            ai_question += "\nInterpreted follow-up: " + effective_question
        answer = ask_groq(ai_question, report, history=history) or format_report(report)

    try:
        audit.record(
            "intelligence.query", actor=request.user, object_type="K8 Intelligence",
            object_ref=report.get("report", "general"), reason="Authorized shop intelligence query",
            ip=client_ip(request),
        )
    except Exception:
        pass

    response = {"ok": True, "answer": answer, "report_type": report.get("report")}
    # Structured product data is kept separate from the AI text so image cards are accurate and safe to render.
    if report.get("report") == "stock_position":
        response["products"] = report.get("stock_products", [])
        response["stock"] = {
            "filter": report.get("stock_filter"),
            "total": report.get("stock_total_matching", 0),
            "offset": report.get("stock_offset", 0),
            "next_offset": report.get("stock_next_offset", 0),
            "has_more": report.get("stock_has_more", False),
            "question": effective_question,
            "currency": report.get("currency", "KES"),
        }
    return JsonResponse(response)
