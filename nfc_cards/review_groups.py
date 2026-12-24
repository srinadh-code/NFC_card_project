"""Review destinations scoped to existing, verified physical fulfilment groups."""
from django.core.exceptions import ValidationError
from django.db.models import Count, F, Q

from analytics.models import TapEvent
from orders.models import OrderRecipient
from .fulfilment import fulfilment_orders, item_recipient_groups, paid_orders, review_partitions
from .models import NfcCard
from .review_urls import validate_review_url


def _review_partitions(orders):
    for order in orders:
        for item, rows, valid in item_recipient_groups(order):
            for members in review_partitions(item, rows, valid):
                if members[0].user_id:
                    yield order, item, members


def original_review_anchors(anchor_ids):
    if not anchor_ids:
        return {}
    orders = paid_orders().filter(recipients__pk__in=anchor_ids).distinct()
    return {
        members[0].pk: members[0]
        for _, item, members in _review_partitions(fulfilment_orders(orders))
        if not item.repeat_source_id and members[0].pk in anchor_ids
    }


def review_groups_from_orders(orders):
    """Return each order's slots with the original owner-controlled destination."""
    partitions = list(_review_partitions(orders))
    anchors = original_review_anchors({item.repeat_source_id for _, item, _ in partitions if item.repeat_source_id})
    groups = []
    for order, item, members in partitions:
        if order.replacement_for_id and not item.repeat_source_id:
            # Historical Review cards share the owner's legacy destination.
            continue
        anchor = members[0]
        if item.repeat_source_id:
            anchor = anchors.get(item.repeat_source_id)
            if anchor is None or anchor.user_id != members[0].user_id:
                continue
            if order.replacement_for_id:
                if order.customer_id != anchor.user_id or order.replacement_for.user_id != anchor.user_id:
                    continue
            elif item.profile_configuration != "SHARED" or anchor.order.customer_id != order.customer_id:
                continue
        groups.append({"anchor": anchor, "members": members, "item": item, "order": order})
    return groups


def review_groups(user_id=None, order_id=None, anchor_id=None, *, order_ids=None):
    orders = paid_orders().filter(items__card_type="REVIEW")
    if user_id is not None:
        orders = orders.filter(recipients__user_id=user_id)
    if order_id is not None:
        orders = orders.filter(pk=order_id)
    if order_ids is not None:
        orders = orders.filter(pk__in=order_ids)
    if anchor_id is not None:
        orders = orders.filter(Q(recipients__pk=anchor_id) | Q(recipients__repeat_source_id=anchor_id))
    return [
        group for group in review_groups_from_orders(fulfilment_orders(orders.distinct().order_by("-placed_at", "-pk")))
        if (user_id is None or group["anchor"].user_id == user_id)
        and (anchor_id is None or group["anchor"].pk == anchor_id)
    ]


def review_groups_by_anchor(groups):
    combined = {}
    for group in groups:
        anchor = group["anchor"]
        combined.setdefault(anchor.pk, {"anchor": anchor, "members": []})["members"].extend(group["members"])
    return combined


def legacy_review_replacements():
    return paid_orders().filter(
        replacement_for__card_type=NfcCard.CardType.REVIEW, replacement_for__status=NfcCard.Status.LOST,
        replacement_for__user_id=F("customer_id"), recipients__user_id=F("customer_id"),
        recipients__repeat_source__isnull=True,
    )


def customer_review_groups(user, cards):
    groups = review_groups_by_anchor(review_groups(user.pk))
    # Match the resolver's first recorded assignment when historical rows
    # refer to the same chip. A stale duplicate cannot claim the card.
    allocated = {}
    for card_id, row_id in OrderRecipient.objects.filter(
        assigned_card_id__in=[card.pk for card in cards],
    ).exclude(order_id__in=legacy_review_replacements().values("pk")).order_by("order", "pk").values_list("assigned_card_id", "pk"):
        allocated.setdefault(card_id, row_id)
    return groups, [card for card in cards if card.pk not in allocated], allocated


def review_card_events(user, cards):
    return {
        row["card_id"]: {"taps": row["taps"], "qr_scans": row["qr_scans"], "total": row["taps"] + row["qr_scans"]}
        for row in TapEvent.objects.filter(customer=user, card_id__in=[card.pk for card in cards]).order_by().values("card_id").annotate(
            taps=Count("pk", filter=Q(action=TapEvent.Action.REVIEW_TAP)),
            qr_scans=Count("pk", filter=Q(action=TapEvent.Action.REVIEW_QR_SCAN)),
        )
    }


def review_event_totals(events):
    totals = {key: sum(event[key] for event in events) for key in ("taps", "qr_scans")}
    return {**totals, "total": totals["taps"] + totals["qr_scans"]}


def card_review_group(card):
    """None means legacy; invalid recorded assignments fail closed instead of falling back."""
    row = OrderRecipient.objects.filter(assigned_card_id=card.pk).select_related("order").first()
    if row is None:
        return None
    if row.order.replacement_for_id and not row.repeat_source_id and row.user_id == card.user_id:
        if legacy_review_replacements().filter(pk=row.order_id).exists():
            return None
        raise ValueError("Invalid Review ownership group.")
    for group in review_groups(user_id=card.user_id, order_id=row.order_id):
        if any(member.pk == row.pk and member.user_id == card.user_id for member in group["members"]):
            return group
    raise ValueError("Invalid Review ownership group.")


def saved_review_destination(url):
    try:
        return validate_review_url(url) or None
    except ValidationError:
        return None


def review_card_is_active(card):
    return (card.status == NfcCard.Status.ACTIVE and card.user_id is not None
            and card.user.is_active and not card.user.recipient_activation_pending)


def review_programming_ready(card, destination, programming_url):
    return bool(card.user_id and destination and programming_url
                and card.status in (NfcCard.Status.ASSIGNED, NfcCard.Status.ACTIVE))


def card_review_destination(card):
    try:
        group = card_review_group(card)
    except ValueError:
        return None
    if group:
        return saved_review_destination(group["anchor"].review_url)
    profile = getattr(card.user, "profile", None)
    return saved_review_destination(profile.google_review_url) if profile else None


def review_card_unavailable(card, destination):
    if not review_card_is_active(card):
        if card.status == NfcCard.Status.ACTIVE:
            return "The recipient account must be active before this card can redirect."
        return "This review card is not active."
    if not destination:
        return "This review card has not been configured."
    return None
