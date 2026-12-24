"""Customer-owned cards and the paid purchase slots that explain them."""
from collections import Counter

from django.db.models import Q

from common.card_products import DIGITAL_CARD_TYPES, recipient_card_type
from orders.models import Order, OrderRecipient

from .fulfilment import valid_assignment
from .models import NfcCard
from .review_groups import customer_review_groups, legacy_review_replacements


def owned_cards(user):
    return list(NfcCard.objects.filter(user=user).exclude(status=NfcCard.Status.UNASSIGNED).select_related("user"))


def card_counts(cards):
    statuses = Counter(card.status for card in cards)
    active = statuses[NfcCard.Status.ACTIVE]
    return {"total": len(cards), "active": active, "inactive": statuses[NfcCard.Status.INACTIVE],
            "lost": statuses[NfcCard.Status.LOST],
            "awaiting_activation": statuses[NfcCard.Status.ASSIGNED]}


def purchase_details(order, configuration, display_name):
    return {"order_id": order.pk, "order_number": order.order_number,
            "configuration": configuration, "display_name": display_name}


def review_purchase_details(anchor, row):
    return {
        **purchase_details(row.order, "EXISTING" if row.repeat_source_id and not row.order.replacement_for_id else anchor.profile_configuration,
                           anchor.review_business_name or anchor.name),
        "review_group_id": str(anchor.pk),
    }


def add_replacement_details(cards, metadata):
    from orders.replacements import replacement_target

    ids = [card.pk for card in cards]
    orders = list(Order.objects.filter(replacement_for__isnull=False).filter(
        Q(replacement_for_id__in=ids) | Q(assigned_card_id__in=ids),
    ).select_related("assigned_card", "replacement_for").prefetch_related("items"))
    replaced = {order.replacement_for_id: order for order in orders}
    issued = {order.assigned_card_id: order for order in orders}
    for card in cards:
        details = metadata.setdefault(card.pk, {})
        if order := issued.get(card.pk):
            details.update(purchase_type="REPLACEMENT", replaces_card_id=order.replacement_for_id,
                           order_id=order.pk, order_number=order.order_number,
                           configuration=order.items.all()[0].profile_configuration)
        elif details.get("order_id"):
            details["purchase_type"] = "ADDITIONAL" if details.get("configuration") == "EXISTING" else "ORIGINAL"
        if card.status != NfcCard.Status.LOST:
            continue
        if order := replaced.get(card.pk):
            new_card = order.assigned_card
            if order.status == Order.Status.CANCELLED or order.payment_status != Order.PaymentStatus.PAID:
                progress = "CANCELLED"
            elif new_card is None:
                progress = "AWAITING_ASSIGNMENT"
            elif new_card.status in (NfcCard.Status.ACTIVE, NfcCard.Status.INACTIVE, NfcCard.Status.LOST, NfcCard.Status.BLOCKED):
                progress = new_card.status
            else:
                progress = "AWAITING_ACTIVATION" if new_card.programmed_at else "ASSIGNED"
            details.update(replacement={"order_number": order.order_number,
                                        "card_id": new_card.pk if new_card else None, "progress": progress})
        else:
            try:
                target = replacement_target(card, card.user)
            except ValueError:
                continue
            details.update(can_order_replacement=True, order_number=target.item.order.order_number,
                           display_name=target.details()["display_name"])


def customer_inventory(user):
    cards = owned_cards(user)
    cards_by_id = {card.pk: card for card in cards}
    reviews = [card for card in cards if card.card_type == NfcCard.CardType.REVIEW]
    groups, legacy_reviews, review_assignments = customer_review_groups(user, reviews)
    metadata = {}
    purchased, pending = Counter(), Counter()
    review_type = NfcCard.CardType.REVIEW

    for group in groups.values():
        for row in group["members"]:
            purchased[review_type] += 1
            if review_assignments.get(row.assigned_card_id) == row.pk and row.user_id == user.pk and valid_assignment(row, review_type):
                metadata[row.assigned_card_id] = review_purchase_details(group["anchor"], row)
            else:
                pending[review_type] += 1

    rows = OrderRecipient.objects.filter(user=user, order__payment_status=Order.PaymentStatus.PAID).exclude(
        order__status=Order.Status.CANCELLED,
    ).select_related("order", "profile", "assigned_card").prefetch_related("order__items")
    profile = getattr(user, "profile", None)
    digital_name = (profile.company or user.full_name) if profile else user.full_name
    for row in rows:
        kind = recipient_card_type(row)
        if kind in DIGITAL_CARD_TYPES:
            purchased[kind] += 1
            if row.assigned_card_id in cards_by_id and valid_assignment(row, kind):
                metadata[row.assigned_card_id] = purchase_details(
                    row.order, "EXISTING" if row.repeat_source_id and not row.order.replacement_for_id else row.profile_configuration,
                    row.profile.company or row.name if row.profile_id and row.profile.user_id == user.pk else digital_name,
                )
            else:
                pending[kind] += 1

    # Historical purchaser-owned orders with no recipient records.
    orders = Order.objects.filter(customer=user, recipients__isnull=True, payment_status=Order.PaymentStatus.PAID).exclude(
        status=Order.Status.CANCELLED,
    ).prefetch_related("items")
    legacy_ids = {card.pk for card in legacy_reviews}
    legacy_name = profile.google_review_business_name if profile else ""
    for order in orders:
        items = list(order.items.all())
        for item in items:
            purchased[item.card_type] += item.qty
            pending[item.card_type] += item.qty
        card = cards_by_id.get(order.assigned_card_id)
        if card and card.pk not in metadata and len(items) == 1 and items[0].card_type == card.card_type:
            is_review = card.pk in legacy_ids
            if card.card_type in DIGITAL_CARD_TYPES or is_review:
                metadata[card.pk] = purchase_details(order, "LEGACY", legacy_name if is_review else digital_name)
                pending[card.card_type] -= 1
    for order in legacy_review_replacements().filter(customer=user).select_related("assigned_card"):
        purchased[review_type] += 1
        if order.assigned_card_id not in legacy_ids:
            pending[review_type] += 1
    for card in cards:
        if card.card_type in DIGITAL_CARD_TYPES:
            metadata.setdefault(card.pk, {"configuration": "LEGACY", "display_name": digital_name})
        elif card.pk in legacy_ids:
            metadata.setdefault(card.pk, {"configuration": "LEGACY", "display_name": legacy_name})
            metadata[card.pk]["review_group_id"] = "legacy"

    add_replacement_details(cards, metadata)
    counts = {
        **card_counts(cards),
        "review_destinations": len(groups) + bool(legacy_reviews),
        "digital": {**card_counts([card for card in cards if card.card_type in DIGITAL_CARD_TYPES]),
                    "purchased": sum(purchased[kind] for kind in DIGITAL_CARD_TYPES),
                    "pending_assignment": sum(pending[kind] for kind in DIGITAL_CARD_TYPES)},
        "review": {**card_counts(reviews), "purchased": purchased[review_type], "pending_assignment": pending[review_type]},
    }
    return cards, metadata, counts
