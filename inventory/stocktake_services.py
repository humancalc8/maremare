"""Controlled stocktake sessions and reconciliation."""
from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from core import audit
from . import movement_rules as mr, services as stock_services
from .models import StockMovement, StocktakeCount, StocktakeSession


class StocktakeError(Exception):
    pass


def _needs_recount(expected, variance):
    magnitude = abs(variance)
    return magnitude >= 5 or (magnitude >= 2 and expected > 0 and magnitude / abs(expected) >= 0.25)


@transaction.atomic
def create_session(user, *, name="", category=None, notes=""):
    if not user.can("stocktake.manage"):
        raise StocktakeError("You are not allowed to start a stocktake.")
    from catalog.models import Product
    now = timezone.now()
    session = StocktakeSession.objects.create(
        name=(name or f"Stocktake {timezone.localdate():%d %b %Y}").strip()[:120],
        category=category, created_by=user, started_at=now, status=StocktakeSession.COUNTING,
        notes=(notes or "").strip()[:250],
    )
    products = Product.objects.filter(active=True).order_by("pk")
    if category:
        products = products.filter(category=category)
    StocktakeCount.objects.bulk_create([
        StocktakeCount(session=session, product_id=p.pk, snapshot_qty=p.stock_qty)
        for p in products.only("pk", "stock_qty")
    ], batch_size=500)
    if not session.counts.exists():
        raise StocktakeError("There are no active products to count in that selection.")
    audit.record("stocktake.started", actor=user, object_type="stocktake", object_ref=session.pk,
                 new={"name": session.name, "products": session.counts.count(),
                      "category": category.pk if category else None})
    return session


def _expected_at(session, product_id, at_time):
    movement_delta = (StockMovement.objects.filter(
        product_id=product_id, created_at__gt=session.started_at, created_at__lte=at_time
    ).aggregate(total=Sum("quantity"))["total"] or 0)
    snapshot = StocktakeCount.objects.only("snapshot_qty").get(
        session=session, product_id=product_id
    ).snapshot_qty
    return snapshot + movement_delta


@transaction.atomic
def submit_count(*, count_id, user, quantity, photo=None, ai_estimate=None, ip=None):
    count = (StocktakeCount.objects.select_for_update()
             .select_related("session", "product").get(pk=count_id))
    session = StocktakeSession.objects.select_for_update().get(pk=count.session_id)
    if session.status != StocktakeSession.COUNTING:
        raise StocktakeError("This stocktake is no longer accepting counts.")
    if not user.can("stocktake.count"):
        raise StocktakeError("You are not allowed to count stock.")
    is_recount = bool(count.counted_at and count.recount_required)
    if count.counted_at and not is_recount:
        raise StocktakeError("This product has already been counted.")
    if is_recount and count.counted_by_id == user.pk:
        raise StocktakeError("A different staff member must perform the recount.")
    try:
        qty = int(quantity)
    except (TypeError, ValueError):
        raise StocktakeError("Enter a whole-number physical quantity.") from None
    if qty < 0 or qty > 2_000_000_000:
        raise StocktakeError("The counted quantity is outside the allowed range.")
    now = timezone.now()
    expected = _expected_at(session, count.product_id, now)
    old_count = count.counted_qty
    count.expected_at_count = expected
    count.counted_qty = qty
    count.variance = qty - expected
    if is_recount:
        count.recount_qty = qty
        count.recounted_by = user
        count.recounted_at = now
    else:
        count.counted_by = user
        count.counted_at = now
    count.recount_required = False if is_recount else _needs_recount(expected, count.variance)
    if photo:
        count.photo = photo
    if ai_estimate not in (None, ""):
        try:
            estimate = int(ai_estimate)
        except (TypeError, ValueError):
            estimate = None
        count.ai_estimate = estimate if estimate is not None and 0 <= estimate <= 2_000_000_000 else None
        count.ai_confirmed = count.ai_estimate == qty
    count.save()
    remaining = session.counts.filter(counted_at__isnull=True).count()
    recounts = session.counts.filter(recount_required=True).count()
    if remaining == 0 and recounts == 0:
        session.status = StocktakeSession.REVIEW
        session.save(update_fields=["status"])
    audit.record("stocktake.product_counted", actor=user, object_type="stocktake_count",
                 object_ref=count.pk, previous={"counted_qty": old_count},
                 new={"product": count.product.name, "counted_qty": qty, "expected_at_count": expected,
                      "variance": count.variance, "recount": is_recount,
                      "ai_estimate": count.ai_estimate, "ai_confirmed": count.ai_confirmed}, ip=ip)
    return count


@transaction.atomic
def request_recount(*, count_id, user, reason=""):
    if not user.can("stocktake.manage"):
        raise StocktakeError("Only a supervisor or manager can request a recount.")
    count = StocktakeCount.objects.select_for_update().select_related("session", "product").get(pk=count_id)
    if count.session.status not in (StocktakeSession.COUNTING, StocktakeSession.REVIEW) or count.counted_at is None:
        raise StocktakeError("That product cannot be sent for recount.")
    count.recount_required = True
    count.save(update_fields=["recount_required"])
    if count.session.status == StocktakeSession.REVIEW:
        count.session.status = StocktakeSession.COUNTING
        count.session.save(update_fields=["status"])
    audit.record("stocktake.recount_requested", actor=user, object_type="stocktake_count",
                 object_ref=count.pk, reason=(reason or "Supervisor requested recount")[:250])
    return count


@transaction.atomic
def approve_session(*, session_id, user, ip=None):
    if not user.can("stocktake.manage"):
        raise StocktakeError("Only a supervisor or manager can approve a stocktake.")
    session = StocktakeSession.objects.select_for_update().get(pk=session_id)
    if session.status != StocktakeSession.REVIEW:
        raise StocktakeError("This stocktake is not ready for approval.")
    counts = list(session.counts.select_related("product").order_by("product_id"))
    if any(c.counted_at is None or c.recount_required for c in counts):
        raise StocktakeError("Every product must be counted and every requested recount completed.")
    if any(c.counted_by_id == user.pk or c.recounted_by_id == user.pk for c in counts):
        raise StocktakeError("A person who counted or recounted this stocktake cannot approve it. Ask another supervisor or manager.")
    changed = []
    for count in counts:
        delta = count.counted_qty - count.expected_at_count
        if delta:
            movement = stock_services.post_movement(
                product_id=count.product_id, movement_type=mr.ADJUST, quantity=delta, user=user,
                approved_by=user, reference=f"STK-{session.pk}",
                reason=f"Physical stocktake adjustment: {session.name}",
            )
            count.adjustment_movement = movement
        count.variance = delta
        count.save(update_fields=["adjustment_movement", "variance"])
        changed.append({"product_id": count.product_id, "counted": count.counted_qty,
                        "expected_at_count": count.expected_at_count, "adjustment": delta})
    session.status = StocktakeSession.APPROVED
    session.approved_by = user
    session.approved_at = timezone.now()
    session.save(update_fields=["status", "approved_by", "approved_at"])
    audit.record("stocktake.approved", actor=user, approver=user, object_type="stocktake",
                 object_ref=session.pk, new={"adjustments": changed}, ip=ip)
    return session
