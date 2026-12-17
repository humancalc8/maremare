from accounts.permissions import RESTRICTED_ACTIONS
from django.urls import reverse
from django.core.mail import send_mail
from django.contrib.auth import get_user_model
from datetime import timedelta
import json
import secrets
import hashlib
"""POS opening flow: supervisor authorization, then cashier login, then shift check."""
from decimal import Decimal, InvalidOperation

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import login, logout
from django.db import IntegrityError, transaction
from django.http import JsonResponse
from django.utils import timezone
from django.shortcuts import redirect, render
from django.views.decorators.http import require_GET, require_http_methods

from accounts import approval_rules, services
from accounts.models import Approval
from accounts.views import BACKEND, user_payload
from core import audit, runtime
from core.decorators import perm_required
from core.http import bad, client_ip, login_required_json, post_json
from core.models import ShopSettings

from .forms import TillLocalServersForm
from .local_servers import normalize_local_server_urls
from .models import (
    CashierShift,
    PosAuthorization,
    RemotePosApprovalRequest,
    RemoteActionApprovalRequest,
    Till,
)

MAX_FLOAT = Decimal("10000000")


def _shift_payload(shift):
    if shift is None:
        return None
    return {"id": shift.pk, "cashier": shift.cashier.display_name,
            "opened_at": shift.opened_at.isoformat(), "opening_float": str(shift.opening_float)}


def _open_shift(till):
    return CashierShift.objects.filter(till=till, closed_at__isnull=True).select_related("cashier").first()


def _clear_shift_lock(shift, user, ip=None):
    if shift.locked_at is None:
        return
    shift.locked_at = None
    shift.save(update_fields=["locked_at"])
    audit.record("pos.session_unlocked", actor=user, approver=shift.authorized_by,
                 object_type="shift", object_ref=shift.pk, till_number=shift.till.number, ip=ip,
                 reason="Cashier session resumed after being locked.")


def _till_from(data):
    try:
        return Till.objects.get(number=int(data.get("till")), active=True)
    except (TypeError, ValueError, Till.DoesNotExist):
        return None


@require_GET
def state(request):
    shop = ShopSettings.load()
    tills = list(Till.objects.filter(active=True).order_by("number").values("number", "name"))
    requested_till = request.GET.get("till") or request.session.get("pos_till")
    try:
        requested_till = int(requested_till) if requested_till else None
    except (TypeError, ValueError):
        requested_till = None
    till = Till.objects.filter(number=requested_till, active=True).first() if requested_till else None
    shift = _open_shift(till) if till else None
    locked_shift = ({"till": till.number, "cashier": shift.cashier.display_name}
                    if shift is not None and shift.locked_at is not None else None)
    return JsonResponse({"ok": True, "shop": shop.shop_name, "tills": tills,
                         "biometric": settings.BIOMETRIC_ENABLED, "till": till.number if till else None,
                         "locked_shift": locked_shift,
                         "cashier_login_without_supervisor": shop.pos_open_policy == ShopSettings.POLICY_CASHIER_LOGIN})


@require_GET
@login_required_json
def local_fallback(request):
    if not request.user.can("sales.make"):
        return bad("POS access is required to view local server addresses.", 403)
    till_number = request.session.get("pos_till")
    shift = (CashierShift.objects.select_related("till")
             .filter(till__number=till_number, cashier=request.user, closed_at__isnull=True).first())
    if shift is None:
        return bad("Open your cashier shift before saving its local server addresses.", 403)
    return JsonResponse({"ok": True, "till": shift.till.number, "name": shift.till.name,
                         "urls": normalize_local_server_urls(shift.till.local_server_urls)})


@perm_required("settings.manage")
@require_http_methods(["GET", "POST"])
def local_connections(request):
    if request.method == "POST":
        try:
            till = Till.objects.get(number=int(request.POST.get("till_number", "")))
        except (Till.DoesNotExist, TypeError, ValueError):
            messages.error(request, "Choose a valid till.")
            return redirect("till-local-connections")
        form = TillLocalServersForm(request.POST)
        if form.is_valid():
            previous = till.local_server_urls
            till.local_server_urls = form.cleaned_data["local_server_urls"]
            till.save(update_fields=["local_server_urls"])
            audit.record("till.local_servers_changed", actor=request.user, object_type="till",
                         object_ref=till.pk, previous={"local_server_urls": previous},
                         new={"local_server_urls": till.local_server_urls}, ip=client_ip(request),
                         till_number=till.number)
            runtime.apply(force=True)
            messages.success(request, f"Local server URLs saved for {till.name}.")
        else:
            messages.error(request, " ".join(
                error for errors in form.errors.values() for error in errors))
        return redirect("till-local-connections")

    rows = []
    for till in Till.objects.order_by("number"):
        form = TillLocalServersForm(initial={
            "local_server_urls": "\n".join(normalize_local_server_urls(till.local_server_urls)),
        })
        rows.append({"till": till, "form": form})
    return render(request, "tills/local_connections.html", {"rows": rows})


@post_json
def authorize(request, data):
    """Step 1: a supervisor/manager authorizes a till for the next cashier login."""
    till = _till_from(data)
    if till is None:
        return bad("Choose a valid till.")
    try:
        _raw, approval = services.grant_approval(
            action="open_pos",
            approver_username=data.get("username"),
            secret=data.get("secret"),
            biometric=data.get("biometric"),
            reason=str(data.get("reason") or "").strip() or "Authorize POS session",
            requester=None,
            till_number=till.number,
            detail={"scope": "till"},
            ip=client_ip(request),
        )
    except services.AuthError as exc:
        return bad(str(exc), 403)
    authorization = PosAuthorization.objects.create(till=till, approval=approval)
    request.session["pos_auth_id"] = authorization.pk
    request.session["pos_till"] = till.number
    return JsonResponse({"ok": True, "till": till.number, "authorized_by": approval.approver.display_name,
                         "owner": services.is_exempt(approval.approver)})


@post_json
def cashier_login(request, data):
    """Step 2: the cashier signs in with their own credentials under the authorization."""
    ip = client_ip(request)
    try:
        user, method = services.authenticate(
            data.get("username"), data.get("secret"), data.get("biometric"), context="cashier", ip=ip)
    except services.AuthError as exc:
        return bad(str(exc), 401)
    if not user.can("sales.make"):
        audit.record("auth.area_denied", actor=user, object_type="pos", ip=ip)
        return bad("You do not have access to the POS.", 403)

    authorization = None
    auth_id = request.session.get("pos_auth_id")
    if auth_id:
        pending = (PosAuthorization.objects.select_related("approval__approver", "till")
                   .filter(pk=auth_id, cancelled_at__isnull=True).first())
        if pending is None:
            return bad(
                "This POS authorization is no longer available. Request approval again.",
                403,
            )

        if (
            pending.cashier_logged_in_at is not None
            or pending.approval.consumed_at is not None
            or timezone.now() >= pending.approval.expires_at
        ):
            return bad(
                "This supervisor authorization has already been used or expired.",
                403,
            )

        remote_username = pending.approval.detail.get("cashier_username")

        if (
            pending.approval.method == "EMAIL"
            and remote_username
            and remote_username.casefold() != user.username.casefold()
        ):
            return bad(
                "This approval was issued for a different cashier account.",
                403,
            )

        authorization = pending

    if authorization is not None:
        with transaction.atomic():
            authorization = (PosAuthorization.objects.select_for_update()
                             .select_related("approval__approver", "till")
                             .filter(pk=authorization.pk, cancelled_at__isnull=True).first())
            logged_in_at = timezone.now()
            if (authorization is None or authorization.cashier_logged_in_at is not None
                    or authorization.approval.consumed_at is not None
                    or logged_in_at >= authorization.approval.expires_at):
                return bad("This supervisor authorization has already been used or expired.", 403)
            till = authorization.till
            if authorization.approval.approver_id == user.pk and not services.is_exempt(user):
                return bad("The authorizing supervisor cannot also be the cashier. Ask another supervisor to authorize.", 403)
            open_shift = _open_shift(till)
            if open_shift is not None and open_shift.cashier_id == user.pk:
                open_shift = CashierShift.objects.select_for_update().select_related(
                    "authorized_by", "till").get(pk=open_shift.pk)
                _clear_shift_lock(open_shift, user, ip)
                if open_shift.authorized_by_id != authorization.approval.approver_id:
                    open_shift.authorized_by = authorization.approval.approver
                    open_shift.save(update_fields=["authorized_by"])
            authorization.cashier = user
            authorization.cashier_logged_in_at = logged_in_at
            authorization.save(update_fields=["cashier", "cashier_logged_in_at"])
            approval = authorization.approval
            approval.consumed_at = logged_in_at
            approval.save(update_fields=["consumed_at"])
            audit.record("pos.session_opened", actor=user, approver=approval.approver, object_type="till",
                         object_ref=till.number, ip=ip, till_number=till.number)
        authorized_by = approval.approver
    elif services.is_exempt(user):
        # The shop owner needs nobody to authorize them. We still write the same records (an approval
        # that is used up at once, and a POS authorization) so shifts, sales and receipts stay consistent.
        till = _till_from(data)
        if till is None:
            return bad("Choose a valid till.")
        shift = _open_shift(till)
        if shift is not None and shift.cashier_id != user.pk:
            return bad(f"This till already has an open shift for {shift.cashier.display_name}.", 409)
        now = timezone.now()
        _raw, token_hash = approval_rules.new_token()
        with transaction.atomic():
            if shift is not None:
                shift = CashierShift.objects.select_for_update().select_related("authorized_by", "till").get(pk=shift.pk)
                _clear_shift_lock(shift, user, ip)
            approval = Approval.objects.create(
                action="open_pos", requester=None, approver=user, method=method,
                reason="Owner opened the POS session", till_number=till.number,
                token_hash=token_hash, expires_at=now, consumed_at=now)
            authorization = PosAuthorization.objects.create(
                till=till, approval=approval, cashier=user, cashier_logged_in_at=now)
            audit.record("pos.session_opened", actor=user, approver=user, object_type="till",
                         object_ref=till.number, reason="Owner (no separate authorization needed)",
                         ip=ip, till_number=till.number)
        authorized_by = user
    else:
        till = _till_from(data)
        if till is None:
            return bad("Choose a valid till.")
        policy = ShopSettings.load().pos_open_policy
        if policy == ShopSettings.POLICY_CASHIER_LOGIN:
            now = timezone.now()
            _raw, token_hash = approval_rules.new_token()
            with transaction.atomic():
                till = Till.objects.select_for_update().filter(pk=till.pk, active=True).first()
                if till is None:
                    return bad("Choose a valid till.")
                shift = _open_shift(till)
                if shift is not None and shift.cashier_id != user.pk:
                    return bad(f"This till already has an open shift for {shift.cashier.display_name}.", 409)
                if shift is not None:
                    shift = CashierShift.objects.select_for_update().select_related(
                        "authorized_by", "till").get(pk=shift.pk)
                    _clear_shift_lock(shift, user, ip)
                approval = Approval.objects.create(
                    action="open_pos", requester=None, approver=user, method=method,
                    reason="Cashier self-authorized under the manager POS opening policy",
                    till_number=till.number, token_hash=token_hash, expires_at=now, consumed_at=now)
                authorization = PosAuthorization.objects.create(
                    till=till, approval=approval, cashier=user, cashier_logged_in_at=now)
                audit.record("pos.session_opened", actor=user, approver=user, object_type="till",
                             object_ref=till.number,
                             reason="Cashier self-authorized under the manager POS opening policy",
                             ip=ip, till_number=till.number)
            authorized_by = user
        else:
            # Optional manager policy: the same cashier may log back in while their own shift is open.
            shift = _open_shift(till)
            resume_ok = (policy == ShopSettings.POLICY_RESUME
                         and shift is not None and shift.cashier_id == user.pk)
            if not resume_ok:
                return bad("Supervisor authorization is required first.", 403)
            authorized_by = shift.authorized_by
            with transaction.atomic():
                shift = CashierShift.objects.select_for_update().select_related("authorized_by", "till").get(pk=shift.pk)
                _clear_shift_lock(shift, user, ip)
                audit.record("pos.session_resumed", actor=user, approver=authorized_by, object_type="till",
                             object_ref=till.number, ip=ip, till_number=till.number)

    login(request, user, backend=BACKEND)
    request.session["pos_till"] = till.number
    request.session["pos_auth_id"] = authorization.pk if authorization else None
    shift = _open_shift(till)
    return JsonResponse({
        "ok": True, "user": user_payload(user), "till": till.number,
        "authorized_by": authorized_by.display_name,
        "shift": _shift_payload(shift if shift and shift.cashier_id == user.pk else None),
        "till_busy_with": shift.cashier.display_name if shift and shift.cashier_id != user.pk else None,
    })


@login_required_json
@post_json
def lock_pos(request, data):
    """Sign out the cashier before the desktop shell sleeps without locking the shared till."""
    till_number = request.session.get("pos_till")
    with transaction.atomic():
        shift = (CashierShift.objects.select_for_update().select_related("till", "authorized_by")
                 .filter(till__number=till_number, cashier=request.user, closed_at__isnull=True).first())
        if shift is None:
            return bad("There is no open shift to lock.", 409)
        if shift.locked_at is not None:
            return bad("This shift is already locked.", 409)
        shift.locked_at = timezone.now()
        shift.save(update_fields=["locked_at"])
        audit.record("pos.session_locked", actor=request.user, approver=shift.authorized_by,
                     object_type="shift", object_ref=shift.pk, till_number=shift.till.number,
                     reason="Cashier signed out for sleep; the same cashier must unlock the till.")
        locked_till = shift.till.number
    logout(request)
    request.session["pos_till"] = locked_till
    return JsonResponse({"ok": True, "till": locked_till})


@post_json
def unlock_pos(request, data):
    """Re-authenticate the same cashier for a locked shift without opening a new supervisor authorization."""
    try:
        till_number = int(data.get("till"))
    except (TypeError, ValueError):
        return bad("Choose the locked till again.")
    till = Till.objects.filter(number=till_number, active=True).first()
    shift = _open_shift(till) if till else None
    if shift is None or shift.locked_at is None:
        return bad("This till is no longer locked.", 409)
    try:
        user, _method = services.authenticate(
            data.get("username"), data.get("secret"), data.get("biometric"), context="cashier",
            ip=client_ip(request))
    except services.AuthError as exc:
        return bad(str(exc), 401)
    if user.pk != shift.cashier_id or not user.can("sales.make"):
        return bad("Only the cashier on this locked shift can unlock it.", 403)
    with transaction.atomic():
        shift = CashierShift.objects.select_for_update().select_related("authorized_by", "till").get(pk=shift.pk)
        if shift.closed_at is not None or shift.locked_at is None:
            return bad("This till is no longer locked.", 409)
        shift.locked_at = None
        shift.save(update_fields=["locked_at"])
        audit.record("pos.session_unlocked", actor=user, approver=shift.authorized_by,
                     object_type="shift", object_ref=shift.pk, till_number=shift.till.number)
    login(request, user, backend=BACKEND)
    authorization = (PosAuthorization.objects.filter(till=shift.till, cashier=user, cancelled_at__isnull=True)
                     .filter(cashier_logged_in_at__isnull=False)
                     .order_by("-created_at").first())
    request.session["pos_till"] = shift.till.number
    request.session["pos_auth_id"] = authorization.pk if authorization else None
    request.session.pop("pos_locked_shift", None)
    return JsonResponse({"ok": True, "user": user_payload(user), "till": shift.till.number,
                         "shift": _shift_payload(shift)})


@post_json
def cancel_authorization(request, data):
    """Cancel the current POS authorization so another supervisor can authorize the session."""
    auth_id = request.session.get("pos_auth_id")
    if not auth_id:
        return JsonResponse({"ok": True})
    with transaction.atomic():
        authorization = (PosAuthorization.objects.select_for_update()
                         .select_related("approval__approver", "till").filter(pk=auth_id).first())
        if authorization is None or authorization.cancelled_at is not None:
            request.session.pop("pos_auth_id", None)
            request.session.pop("pos_till", None)
            return JsonResponse({"ok": True})
        if authorization.cashier_logged_in_at and (
                not request.user.is_authenticated or authorization.cashier_id != request.user.pk):
            return bad("Only the logged-in cashier can change this pending opening.", 403)
        authorization.cancelled_at = timezone.now()
        authorization.save(update_fields=["cancelled_at"])
        audit.record("pos.authorization_cancelled", actor=request.user if request.user.is_authenticated else None,
                     approver=authorization.approval.approver, object_type="till",
                     object_ref=authorization.till.number, reason="POS authorization cancelled.",
                     till_number=authorization.till.number)
    if request.user.is_authenticated:
        logout(request)
    request.session.pop("pos_auth_id", None)
    request.session.pop("pos_till", None)
    return JsonResponse({"ok": True})


@post_json
def change_till(request, data):
    """Move a pending POS opening to another till (till 1 <-> till 2).

    Allowed at any step before the shift is open: after supervisor authorization, after the cashier has
    logged in, or when the chosen till turns out to be busy. The supervisor's authorization travels with
    the opening, so nobody has to sign in again, unless the shop sets POS_TILL_CHANGE_REAUTH = True in
    settings, in which case the opening is cancelled and the supervisor must authorize the new till.
    A till whose shift is open for this same cashier cannot be left this way (close the shift first).
    """
    new_till = _till_from(data)
    if new_till is None:
        return bad("Choose a valid till.")
    auth_id = request.session.get("pos_auth_id")
    if not auth_id:
        return bad("There is no pending POS opening. Choose the till on the supervisor step.", 409)
    ip = client_ip(request)
    with transaction.atomic():
        authorization = (PosAuthorization.objects.select_for_update()
                         .select_related("approval__approver", "till")
                         .filter(pk=auth_id, cancelled_at__isnull=True).first())
        if authorization is None:
            return bad("There is no pending POS opening. Choose the till on the supervisor step.", 409)
        if authorization.cashier_logged_in_at and (
                not request.user.is_authenticated or authorization.cashier_id != request.user.pk):
            return bad("Only the logged-in cashier can change the till on this opening.", 403)
        old_till = authorization.till
        mine_open = _open_shift(old_till)
        if mine_open is not None and authorization.cashier_id and mine_open.cashier_id == authorization.cashier_id:
            return bad("Your shift is already open on this till. Close it with a cash-up before changing till.", 409)
        new_shift = _open_shift(new_till)

        if new_till.pk != old_till.pk:
            if getattr(settings, "POS_TILL_CHANGE_REAUTH", False):
                authorization.cancelled_at = timezone.now()
                authorization.save(update_fields=["cancelled_at"])
                audit.record("pos.till_changed_reauth_required",
                             actor=request.user if request.user.is_authenticated else None,
                             approver=authorization.approval.approver, object_type="till",
                             object_ref=new_till.number, previous={"till": old_till.number},
                             new={"till": new_till.number}, ip=ip, till_number=new_till.number,
                             reason="Till changed before shift open; supervisor must authorize again.")
                reauthorize = True
            else:
                reauthorize = False
                authorization.till = new_till
                authorization.save(update_fields=["till"])
                approval = authorization.approval
                approval.till_number = new_till.number
                approval.save(update_fields=["till_number"])
                audit.record("pos.till_changed_before_shift",
                             actor=request.user if request.user.is_authenticated else None,
                             approver=approval.approver, object_type="till", object_ref=new_till.number,
                             previous={"till": old_till.number}, new={"till": new_till.number},
                             ip=ip, till_number=new_till.number)
        else:
            reauthorize = False

    if reauthorize:
        if request.user.is_authenticated:
            logout(request)
        request.session.pop("pos_auth_id", None)
        request.session["pos_till"] = new_till.number
        return JsonResponse({"ok": True, "till": new_till.number, "till_name": new_till.name,
                             "reauthorize": True, "shift": None, "till_busy_with": None})

    request.session["pos_till"] = new_till.number
    mine = new_shift if (new_shift and request.user.is_authenticated
                         and new_shift.cashier_id == request.user.pk) else None
    return JsonResponse({
        "ok": True, "till": new_till.number, "till_name": new_till.name, "reauthorize": False,
        "shift": _shift_payload(mine),
        "till_busy_with": new_shift.cashier.display_name if new_shift and mine is None else None,
    })


@login_required_json
@post_json
def change_cashier(request, data):
    """Cancel this cashier's consumed opening so a supervisor can authorize the till again."""
    auth_id = request.session.get("pos_auth_id")
    with transaction.atomic():
        authorization = (PosAuthorization.objects.select_for_update()
                         .select_related("approval__approver", "till")
                         .filter(pk=auth_id, cashier=request.user, cancelled_at__isnull=True).first())
        if authorization is None:
            return bad("There is no pending POS opening to change.", 409)
        if _open_shift(authorization.till) is not None:
            return bad("The shift is already open; the cashier cannot be changed.", 409)
        authorization.cancelled_at = timezone.now()
        authorization.save(update_fields=["cancelled_at"])
        audit.record("pos.cashier_changed_before_shift", actor=request.user,
                     approver=authorization.approval.approver, object_type="till",
                     object_ref=authorization.till.number, till_number=authorization.till.number)
        saved_till = authorization.till.number
    logout(request)
    request.session.pop("pos_auth_id", None)
    request.session["pos_till"] = saved_till
    return JsonResponse({"ok": True, "reauthorize": True, "till": saved_till})


@login_required_json
@post_json
def open_shift(request, data):
    """Step 3: open the cashier's shift on this till with an opening float."""
    till_number = request.session.get("pos_till")
    auth_id = request.session.get("pos_auth_id")
    if not till_number or not request.user.can("sales.make"):
        return bad("Open the POS from the cashier shortcut first.", 403)
    authorization = (PosAuthorization.objects.select_related("approval__approver")
                     .filter(pk=auth_id, cashier=request.user, cashier_logged_in_at__isnull=False,
                             cancelled_at__isnull=True).first()) if auth_id else None
    if authorization is None:
        return bad("Supervisor authorization is required to open a shift.", 403)
    try:
        opening_float = Decimal(str(data.get("opening_float", ""))).quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError):
        return bad("Enter the opening cash float.")
    if not opening_float.is_finite() or opening_float < 0 or opening_float > MAX_FLOAT:
        return bad("Opening float is not valid.")
    try:
        with transaction.atomic():
            till = Till.objects.select_for_update().get(number=till_number)
            if _open_shift(till):
                return bad("This till already has an open shift.", 409)
            shift = CashierShift.objects.create(
                till=till, cashier=request.user, authorized_by=authorization.approval.approver,
                opening_float=opening_float)
            audit.record("shift.opened", actor=request.user, approver=authorization.approval.approver,
                         object_type="shift", object_ref=shift.pk, new={"opening_float": str(opening_float)},
                         ip=client_ip(request), till_number=till.number)
    except IntegrityError:
        return bad("This till already has an open shift.", 409)
    return JsonResponse({"ok": True, "shift": _shift_payload(shift)})


@login_required_json
def shift_state(request):
    till_number = request.session.get("pos_till")
    till = Till.objects.filter(number=till_number).first() if till_number else None
    shift = _open_shift(till) if till else None
    if shift is not None and shift.locked_at is not None:
        if shift.cashier_id == request.user.pk:
            with transaction.atomic():
                shift = CashierShift.objects.select_for_update().select_related("authorized_by", "till").get(pk=shift.pk)
                _clear_shift_lock(shift, request.user, client_ip(request))
        else:
            return JsonResponse({"ok": True, "till": till_number, "shift": None,
                                 "till_busy_with": shift.cashier.display_name})
    mine = shift if shift and shift.cashier_id == request.user.pk else None
    return JsonResponse({"ok": True, "till": till_number, "shift": _shift_payload(mine)})


# --- Manager / supervisor screen: tills, shifts, recent sales, eTIMS status ------------------------------

def _overview_view(request):
    from django.db.models import Count, Sum

    from sales import etims
    from sales.models import EtimsSubmission, Sale

    today = timezone.localdate()
    tills = []
    for till in Till.objects.filter(active=True):
        shift = _open_shift(till)
        done = Sale.objects.filter(till=till, status=Sale.COMPLETED, completed_at__date=today)
        agg = done.aggregate(n=Count("id"), t=Sum("total"))
        tills.append({"till": till, "shift": shift, "count": agg["n"] or 0, "total": agg["t"] or Decimal("0.00")})
    recent = (Sale.objects.filter(status=Sale.COMPLETED).select_related("till", "cashier", "etims")
              .order_by("-completed_at")[:30])
    return render(request, "core/tills_overview.html", {
        "tills": tills, "recent": recent, "can_reprint": request.user.can("receipts.reprint"),
        "can_manage_till_connections": request.user.can("settings.manage"),
        "etims_on": etims.enabled(), "etims_problems": etims.config_problems() if etims.enabled() else [],
        "etims_counts": etims.counts(), "REJECTED": EtimsSubmission.REJECTED,
    })


from core.decorators import perm_required  # noqa: E402

overview = perm_required("shifts.view_all", "sales.view_all")(_overview_view)


def _remote_hash(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


@post_json
def remote_approval_request(request, data):
    till = _till_from(data)
    cashier_username = str(data.get("cashier_username") or "").strip()

    if till is None:
        return bad("Choose a valid till.")

    if not cashier_username:
        return bad("Enter the cashier username.")

    if len(cashier_username) > 150:
        return bad("The cashier username is too long.")

    shop = ShopSettings.load()
    owner_email = (
        shop.remote_approval_email.strip()
        or getattr(settings, "POS_OWNER_EMAIL", "").strip()
    )

    if not owner_email:
        return bad("The remote approval email has not been configured.", 503)

    User = get_user_model()
    owner = User.objects.filter(
        email__iexact=owner_email,
        is_active=True,
        is_manager=True,
    ).first()

    if owner is None:
        return bad(
            "The approval email must belong to an active manager account. "
            "Update the manager's email address or the shop approval email.",
            400,
        )

    cashier = User.objects.filter(
        username__iexact=cashier_username,
        is_active=True,
    ).first()

    if cashier is None:
        return bad("That cashier account does not exist or is inactive.", 400)

    if not cashier.can("sales.make"):
        return bad("That account is not authorized to use the POS.", 403)
    now = timezone.now()
    raw_token = secrets.token_urlsafe(32)
    poll_token = secrets.token_urlsafe(32)

    approval_request = RemotePosApprovalRequest.objects.create(
        till=till,
        cashier_username=cashier_username,
        reason="Authorize POS opening",
        token_hash=_remote_hash(raw_token),
        poll_token_hash=_remote_hash(poll_token),
        expires_at=now + timedelta(minutes=10),
    )

    request.session["remote_pos_request_id"] = approval_request.pk
    request.session["remote_pos_poll_token"] = poll_token

    path = reverse(
        "pos-remote-decision",
        kwargs={"token": raw_token},
    )

    public_url = getattr(settings, "POS_PUBLIC_URL", "").strip().rstrip("/")
    approval_url = (
        public_url + path
        if public_url
        else request.build_absolute_uri(path)
    )

    subject = f"POS opening approval requested — Till {till.number}"

    message = (
        "A cashier is requesting permission to open a POS till.\n\n"
        f"Shop: {shop.shop_name}\n"
        f"Till: {till.name} (Till {till.number})\n"
        f"Cashier username: {cashier_username}\n"
        "Request: Authorize POS opening\n"
        "Expiry: 10 minutes\n\n"
        "Open this secure link to review and approve or reject:\n"
        f"{approval_url}\n\n"
        "If you did not expect this request, reject it or ignore it. "
        "The link can only be used once."
    )

    try:
        send_mail(
            subject,
            message,
            settings.DEFAULT_FROM_EMAIL,
            [owner_email],
            fail_silently=False,
        )
    except Exception:
        approval_request.status = RemotePosApprovalRequest.STATUS_FAILED
        approval_request.save(update_fields=["status"])
        request.session.pop("remote_pos_request_id", None)
        request.session.pop("remote_pos_poll_token", None)
        return bad("The approval email could not be sent. Check the email settings.", 503)

    audit.record(
        "pos.remote_approval_requested",
        actor=None,
        object_type="till",
        object_ref=till.number,
        reason=f"Remote approval requested for cashier {cashier_username}.",
        till_number=till.number,
        ip=client_ip(request),
    )

    return JsonResponse({
        "ok": True,
        "message": "Approval request sent. Waiting for the owner.",
        "expires_in": 600,
    })


def remote_approval_status(request):
    request_id = request.session.get("remote_pos_request_id")
    poll_token = request.session.get("remote_pos_poll_token")

    if not request_id or not poll_token:
        return bad("No pending remote approval request was found.", 404)

    approval_request = RemotePosApprovalRequest.objects.filter(
        pk=request_id,
    ).select_related("till", "authorization").first()

    if approval_request is None:
        return bad("Approval request not found.", 404)

    if not secrets.compare_digest(
        approval_request.poll_token_hash,
        _remote_hash(poll_token),
    ):
        return bad("Invalid approval session.", 403)

    if (
        approval_request.status == RemotePosApprovalRequest.STATUS_PENDING
        and timezone.now() >= approval_request.expires_at
    ):
        approval_request.status = RemotePosApprovalRequest.STATUS_EXPIRED
        approval_request.save(update_fields=["status"])

    if approval_request.status == RemotePosApprovalRequest.STATUS_APPROVED:
        authorization = approval_request.authorization

        if authorization is None:
            return bad("The approval record is incomplete. Contact the manager.", 500)

        request.session["pos_auth_id"] = authorization.pk
        request.session["pos_till"] = approval_request.till.number

        request.session.pop("remote_pos_request_id", None)
        request.session.pop("remote_pos_poll_token", None)

        return JsonResponse({
            "ok": True,
            "status": "APPROVED",
            "till": approval_request.till.number,
            "authorized_by": approval_request.decision_by.display_name,
        })

    return JsonResponse({
        "ok": True,
        "status": approval_request.status,
        "message": {
            "PENDING": "Waiting for the owner to respond.",
            "REJECTED": "The owner rejected this request.",
            "EXPIRED": "This approval request expired. Please request approval again.",
            "FAILED": "The approval email could not be sent.",
        }.get(approval_request.status, "Approval is not available."),
    })


def remote_approval_decision(request, token):
    token_hash = _remote_hash(token)

    approval_request = RemotePosApprovalRequest.objects.filter(
        token_hash=token_hash,
    ).select_related("till").first()

    if approval_request is None:
        return render(
            request,
            "tills/remote_approval_result.html",
            {"message": "This approval link is invalid."},
            status=404,
        )

    if approval_request.status != RemotePosApprovalRequest.STATUS_PENDING:
        return render(
            request,
            "tills/remote_approval_result.html",
            {"message": "This request has already been handled or is no longer available."},
        )

    if timezone.now() >= approval_request.expires_at:
        approval_request.status = RemotePosApprovalRequest.STATUS_EXPIRED
        approval_request.save(update_fields=["status"])
        return render(
            request,
            "tills/remote_approval_result.html",
            {"message": "This approval request has expired. Ask the cashier to send another request."},
        )

    if request.method == "GET":
        return render(
            request,
            "tills/remote_approval_decision.html",
            {"approval_request": approval_request},
        )

    decision = request.POST.get("decision")

    if decision not in ("approve", "reject"):
        return bad("Invalid decision.", 400)

    shop = ShopSettings.load()
    owner_email = (
        shop.remote_approval_email.strip()
        or getattr(settings, "POS_OWNER_EMAIL", "").strip()
    )

    User = get_user_model()
    owner = User.objects.filter(
        email__iexact=owner_email,
        is_active=True,
        is_manager=True,
    ).first()

    if owner is None:
        return bad("The configured approval manager is not active.", 403)

    with transaction.atomic():
        approval_request = (
            RemotePosApprovalRequest.objects.select_for_update()
            .select_related("till")
            .get(pk=approval_request.pk)
        )

        if approval_request.status != RemotePosApprovalRequest.STATUS_PENDING:
            return bad("This request has already been handled.", 409)

        if timezone.now() >= approval_request.expires_at:
            approval_request.status = RemotePosApprovalRequest.STATUS_EXPIRED
            approval_request.save(update_fields=["status"])
            return bad("This approval request has expired.", 410)

        approval_request.decision_by = owner
        approval_request.decided_at = timezone.now()

        if decision == "reject":
            approval_request.status = RemotePosApprovalRequest.STATUS_REJECTED
            approval_request.save(
                update_fields=["status", "decision_by", "decided_at"]
            )

            audit.record(
                "pos.remote_approval_rejected",
                actor=owner,
                object_type="till",
                object_ref=approval_request.till.number,
                reason=f"Remote POS opening rejected for {approval_request.cashier_username}.",
                till_number=approval_request.till.number,
                ip=client_ip(request),
            )

            message = "You rejected the POS opening request."

        else:
            raw_approval_token, token_hash = approval_rules.new_token()
            now = timezone.now()

            approval = Approval.objects.create(
                action="open_pos",
                requester=None,
                approver=owner,
                method="EMAIL",
                reason="Remote approval of POS opening",
                object_ref=f"till:{approval_request.till.number}",
                till_number=approval_request.till.number,
                detail={
                    "scope": "till",
                    "remote": True,
                    "cashier_username": approval_request.cashier_username,
                    "remote_request_id": approval_request.pk,
                },
                token_hash=token_hash,
                expires_at=now + timedelta(minutes=10),
            )

            authorization = PosAuthorization.objects.create(
                till=approval_request.till,
                approval=approval,
            )

            approval_request.authorization = authorization
            approval_request.status = RemotePosApprovalRequest.STATUS_APPROVED
            approval_request.save(
                update_fields=[
                    "authorization",
                    "status",
                    "decision_by",
                    "decided_at",
                ]
            )

            audit.record(
                "pos.remote_approval_granted",
                actor=owner,
                approver=owner,
                object_type="till",
                object_ref=approval_request.till.number,
                reason=f"Remote POS opening approved for {approval_request.cashier_username}.",
                till_number=approval_request.till.number,
                ip=client_ip(request),
            )

            message = "You approved the POS opening request."

    return render(
        request,
        "tills/remote_approval_result.html",
        {"message": message},
    )



@require_GET
@login_required_json
def manager_remote_approval_queue(request):
    """Pending POS-opening requests for the configured owner dashboard."""
    shop = ShopSettings.load()
    owner_email = (shop.remote_approval_email or getattr(settings, "POS_OWNER_EMAIL", "")).strip()
    if not request.user.is_manager or not owner_email or request.user.email.lower() != owner_email.lower():
        return bad("Only the configured owner can review POS opening requests.", 403)

    now = timezone.now()
    RemotePosApprovalRequest.objects.filter(
        status=RemotePosApprovalRequest.STATUS_PENDING,
        expires_at__lte=now,
    ).update(status=RemotePosApprovalRequest.STATUS_EXPIRED)

    rows = RemotePosApprovalRequest.objects.filter(
        status=RemotePosApprovalRequest.STATUS_PENDING,
        expires_at__gt=now,
    ).select_related("till").order_by("created_at")[:20]
    return JsonResponse({
        "ok": True,
        "requests": [{
            "id": row.pk,
            "cashier": row.cashier_username,
            "till": row.till.number,
            "till_name": row.till.name,
            "created_at": row.created_at.isoformat(),
            "expires_at": row.expires_at.isoformat(),
        } for row in rows],
    })


@login_required_json
@post_json
def manager_remote_approval_decision(request, data):
    """Allow the configured owner to approve/reject from the signed-in dashboard."""
    shop = ShopSettings.load()
    owner_email = (shop.remote_approval_email or getattr(settings, "POS_OWNER_EMAIL", "")).strip()
    if not request.user.is_manager or not owner_email or request.user.email.lower() != owner_email.lower():
        return bad("Only the configured owner can review POS opening requests.", 403)

    try:
        request_id = int(data.get("request_id"))
    except (TypeError, ValueError):
        return bad("Invalid approval request.", 400)
    decision = str(data.get("decision", "")).lower()
    if decision not in ("approve", "reject"):
        return bad("Choose approve or reject.", 400)

    with transaction.atomic():
        approval_request = (RemotePosApprovalRequest.objects.select_for_update()
            .select_related("till").filter(pk=request_id).first())
        if approval_request is None:
            return bad("Approval request not found.", 404)
        if approval_request.status != RemotePosApprovalRequest.STATUS_PENDING:
            return bad("This request has already been handled.", 409)
        if timezone.now() >= approval_request.expires_at:
            approval_request.status = RemotePosApprovalRequest.STATUS_EXPIRED
            approval_request.save(update_fields=["status"])
            return bad("This request has expired. Ask the cashier to request again.", 410)

        approval_request.decision_by = request.user
        approval_request.decided_at = timezone.now()
        if decision == "reject":
            approval_request.status = RemotePosApprovalRequest.STATUS_REJECTED
            approval_request.save(update_fields=["status", "decision_by", "decided_at"])
            audit.record(
                "pos.remote_approval_rejected", actor=request.user,
                object_type="till", object_ref=approval_request.till.number,
                reason=f"Owner rejected POS opening for {approval_request.cashier_username}.",
                till_number=approval_request.till.number, ip=client_ip(request),
            )
            return JsonResponse({"ok": True, "status": "REJECTED"})

        _raw_token, token_hash = approval_rules.new_token()
        approval = Approval.objects.create(
            action="open_pos", requester=None, approver=request.user, method="EMAIL",
            reason="Owner dashboard approval of POS opening",
            object_ref=f"till:{approval_request.till.number}",
            till_number=approval_request.till.number,
            detail={"scope": "till", "remote": True,
                    "cashier_username": approval_request.cashier_username,
                    "remote_request_id": approval_request.pk},
            token_hash=token_hash, expires_at=timezone.now() + timedelta(minutes=10),
        )
        authorization = PosAuthorization.objects.create(till=approval_request.till, approval=approval)
        approval_request.authorization = authorization
        approval_request.status = RemotePosApprovalRequest.STATUS_APPROVED
        approval_request.save(update_fields=["authorization", "status", "decision_by", "decided_at"])
        audit.record(
            "pos.remote_approval_granted", actor=request.user, approver=request.user,
            object_type="till", object_ref=approval_request.till.number,
            reason=f"Owner approved POS opening for {approval_request.cashier_username}.",
            till_number=approval_request.till.number, ip=client_ip(request),
        )
    return JsonResponse({"ok": True, "status": "APPROVED"})


def remote_action_request(request):
    if not request.user.is_authenticated:
        return bad("Please sign in again.", 401)

    try:
        data = json.loads(request.body or "{}")
    except (TypeError, ValueError):
        return bad("Invalid request.", 400)

    action = str(data.get("action", "")).strip()
    allowed_actions = {
        "exceptional_discount",
        "void_sale",
        "refund",
        "negative_stock_sale",
    }

    if action not in allowed_actions:
        return bad("This action cannot use remote approval.", 400)

    if not services.needs_approval(request.user, action):
        return bad("This action does not require supervisor approval.", 400)

    shift = (
        CashierShift.objects
        .select_related("till", "cashier")
        .filter(
            cashier=request.user,
            closed_at__isnull=True,
            locked_at__isnull=True,
        )
        .first()
    )

    if shift is None:
        return bad("Your active till shift could not be found.", 403)

    object_ref = str(data.get("object_ref", "")).strip()
    detail = data.get("detail") or {}

    if not object_ref or len(object_ref) > 100 or not isinstance(detail, dict):
        return bad("The approval request details are invalid.", 400)

    shop = ShopSettings.load()
    owner_email = (
        shop.remote_approval_email.strip()
        or getattr(settings, "POS_OWNER_EMAIL", "").strip()
    )

    User = get_user_model()
    owner = User.objects.filter(
        email__iexact=owner_email,
        is_active=True,
        is_manager=True,
    ).first()

    if owner is None:
        return bad("The remote approval email is not configured for an active manager.", 503)

    raw_token = secrets.token_urlsafe(32)
    poll_token = secrets.token_urlsafe(32)
    now = timezone.now()

    approval_request = RemoteActionApprovalRequest.objects.create(
        till=shift.till,
        requester=request.user,
        action=action,
        object_ref=object_ref,
        detail=detail,
        reason=str(data.get("reason", ""))[:250],
        token_hash=_remote_hash(raw_token),
        poll_token_hash=_remote_hash(poll_token),
        expires_at=now + timedelta(minutes=10),
    )

    request.session["remote_action_request_id"] = approval_request.pk
    request.session["remote_action_poll_token"] = poll_token

    path = reverse(
        "pos-remote-action-decision",
        kwargs={"token": raw_token},
    )
    public_url = getattr(settings, "POS_PUBLIC_URL", "").strip().rstrip("/")
    approval_url = public_url + path if public_url else request.build_absolute_uri(path)

    action_label = RESTRICTED_ACTIONS[action]["label"]

    message = (
        "A cashier is requesting remote authorization.\n\n"
        f"Shop: {shop.shop_name}\n"
        f"Till: {shift.till.name} (Till {shift.till.number})\n"
        f"Cashier: {request.user.get_username()}\n"
        f"Action: {action_label}\n"
        f"Reference: {object_ref}\n"
        f"Details: {json.dumps(detail, ensure_ascii=False, default=str)}\n\n"
        "This request expires in 10 minutes.\n"
        "Review and approve or reject it using this secure link:\n"
        f"{approval_url}\n\n"
        "If you did not expect this request, reject it or ignore it."
    )

    try:
        send_mail(
            f"POS authorization required — {action_label} — Till {shift.till.number}",
            message,
            settings.DEFAULT_FROM_EMAIL,
            [owner_email],
            fail_silently=False,
        )
    except Exception:
        approval_request.status = RemoteActionApprovalRequest.STATUS_FAILED
        approval_request.save(update_fields=["status"])
        request.session.pop("remote_action_request_id", None)
        request.session.pop("remote_action_poll_token", None)
        return bad("The approval email could not be sent. Check the email settings.", 503)

    audit.record(
        "pos.remote_action_requested",
        actor=request.user,
        object_type="remote_action_approval",
        object_ref=approval_request.pk,
        reason=f"Remote approval requested: {action_label}.",
        till_number=shift.till.number,
        ip=client_ip(request),
    )

    return JsonResponse({
        "ok": True,
        "message": "Remote approval request sent.",
        "expires_in": 600,
    })


def remote_action_status(request):
    if not request.user.is_authenticated:
        return bad("Please sign in again.", 401)

    request_id = request.session.get("remote_action_request_id")
    poll_token = request.session.get("remote_action_poll_token")

    if not request_id or not poll_token:
        return bad("No pending remote approval was found.", 404)

    approval_request = RemoteActionApprovalRequest.objects.filter(
        pk=request_id,
        requester=request.user,
    ).select_related("till", "decision_by").first()

    if approval_request is None:
        return bad("Approval request not found.", 404)

    if not secrets.compare_digest(
        approval_request.poll_token_hash,
        _remote_hash(poll_token),
    ):
        return bad("Invalid approval session.", 403)

    if (
        approval_request.status == RemoteActionApprovalRequest.STATUS_PENDING
        and timezone.now() >= approval_request.expires_at
    ):
        approval_request.status = RemoteActionApprovalRequest.STATUS_EXPIRED
        approval_request.save(update_fields=["status"])

    if approval_request.status == RemoteActionApprovalRequest.STATUS_APPROVED:
        with transaction.atomic():
            approval_request = (
                RemoteActionApprovalRequest.objects
                .select_for_update()
                .select_related("till", "decision_by")
                .get(pk=approval_request.pk)
            )

            if approval_request.status == RemoteActionApprovalRequest.STATUS_APPROVED:
                raw_approval_token, token_hash = approval_rules.new_token()

                approval = Approval.objects.create(
                    action=approval_request.action,
                    requester=approval_request.requester,
                    approver=approval_request.decision_by,
                    method="EMAIL",
                    reason=approval_request.reason or "Remote manager approval",
                    object_ref=approval_request.object_ref,
                    till_number=approval_request.till.number,
                    detail={
                        **approval_request.detail,
                        "remote_action_request_id": approval_request.pk,
                    },
                    token_hash=token_hash,
                    expires_at=timezone.now() + timedelta(minutes=5),
                )

                approval_request.approval = approval
                approval_request.status = RemoteActionApprovalRequest.STATUS_DELIVERED
                approval_request.delivered_at = timezone.now()
                approval_request.save(
                    update_fields=["approval", "status", "delivered_at"]
                )

                audit.record(
                    "pos.remote_action_token_delivered",
                    actor=approval_request.requester,
                    approver=approval_request.decision_by,
                    object_type="remote_action_approval",
                    object_ref=approval_request.pk,
                    reason=f"Remote approval delivered for {approval_request.action}.",
                    till_number=approval_request.till.number,
                    ip=client_ip(request),
                )

                request.session.pop("remote_action_request_id", None)
                request.session.pop("remote_action_poll_token", None)

                return JsonResponse({
                    "ok": True,
                    "status": "APPROVED",
                    "approval_token": raw_approval_token,
                })

    return JsonResponse({
        "ok": True,
        "status": approval_request.status,
        "message": {
            "PENDING": "Waiting for the manager to respond.",
            "REJECTED": "The manager rejected this request.",
            "EXPIRED": "This request expired. Please request approval again.",
            "FAILED": "The approval email could not be sent.",
            "DELIVERED": "The approval has already been delivered.",
        }.get(approval_request.status, "Approval is not available."),
    })


def remote_action_decision(request, token):
    approval_request = RemoteActionApprovalRequest.objects.filter(
        token_hash=_remote_hash(token),
    ).select_related("till", "requester").first()

    if approval_request is None:
        return render(
            request,
            "tills/remote_action_result.html",
            {"message": "This approval link is invalid."},
            status=404,
        )

    if approval_request.status != RemoteActionApprovalRequest.STATUS_PENDING:
        return render(
            request,
            "tills/remote_action_result.html",
            {"message": "This request has already been handled or is no longer available."},
        )

    if timezone.now() >= approval_request.expires_at:
        approval_request.status = RemoteActionApprovalRequest.STATUS_EXPIRED
        approval_request.save(update_fields=["status"])
        return render(
            request,
            "tills/remote_action_result.html",
            {"message": "This request has expired. Ask the cashier to request approval again."},
        )

    shop = ShopSettings.load()
    owner_email = (
        shop.remote_approval_email.strip()
        or getattr(settings, "POS_OWNER_EMAIL", "").strip()
    )

    User = get_user_model()
    owner = User.objects.filter(
        email__iexact=owner_email,
        is_active=True,
        is_manager=True,
    ).first()

    if owner is None:
        return render(
            request,
            "tills/remote_action_result.html",
            {"message": "The configured approval manager is not active."},
            status=403,
        )

    if request.method == "GET":
        return render(
            request,
            "tills/remote_action_decision.html",
            {
                "approval_request": approval_request,
                "action_label": RESTRICTED_ACTIONS[approval_request.action]["label"],
            },
        )

    decision = request.POST.get("decision", "").lower()
    if decision not in ("approve", "reject"):
        return bad("Invalid decision.", 400)

    with transaction.atomic():
        approval_request = (
            RemoteActionApprovalRequest.objects
            .select_for_update()
            .select_related("till", "requester")
            .get(pk=approval_request.pk)
        )

        if approval_request.status != RemoteActionApprovalRequest.STATUS_PENDING:
            return bad("This request has already been handled.", 409)

        if timezone.now() >= approval_request.expires_at:
            approval_request.status = RemoteActionApprovalRequest.STATUS_EXPIRED
            approval_request.save(update_fields=["status"])
            return bad("This request has expired.", 410)

        approval_request.decision_by = owner
        approval_request.decided_at = timezone.now()

        if decision == "approve":
            approval_request.status = RemoteActionApprovalRequest.STATUS_APPROVED
            event = "pos.remote_action_approved"
            message = "You approved this request. The cashier can now continue."
        else:
            approval_request.status = RemoteActionApprovalRequest.STATUS_REJECTED
            event = "pos.remote_action_rejected"
            message = "You rejected this request."

        approval_request.save(
            update_fields=["decision_by", "decided_at", "status"]
        )

        audit.record(
            event,
            actor=owner,
            object_type="remote_action_approval",
            object_ref=approval_request.pk,
            reason=f"{approval_request.action}: {decision}.",
            till_number=approval_request.till.number,
            ip=client_ip(request),
        )

    return render(
        request,
        "tills/remote_action_result.html",
        {"message": message},
    )
