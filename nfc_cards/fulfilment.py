"""Read paid physical-card entitlements from existing item and recipient snapshots."""
from django.db.models import Exists, OuterRef, Prefetch, Q

from common.card_products import DIGITAL_CARD_TYPES, recipient_card_type
from orders.models import Order, OrderRecipient, Transaction
from .models import NfcCard


def paid_orders():
    return Order.objects.filter(payment_status=Order.PaymentStatus.PAID).exclude(
        status=Order.Status.CANCELLED,
    ).annotate(_paid_ledger=Exists(Transaction.objects.filter(
        order_id=OuterRef("pk"), status=Order.PaymentStatus.PAID,
    ))).filter(_paid_ledger=True)


def fulfilment_orders(queryset=None):
    return (queryset if queryset is not None else paid_orders()).select_related(
        "customer", "assigned_card__user__profile", "replacement_for",
    ).prefetch_related("items", Prefetch("recipients", queryset=OrderRecipient.objects.select_related(
        "user", "profile", "assigned_card__user__profile",
    ).order_by("pk")))


def item_recipient_groups(order):
    """Match the existing checkout slot order; never invent missing recipients.

    Shared slots carry the item index. Individual slots are stored in item
    order. Refuse inconsistent snapshots rather than guessing a recipient.
    """
    items = sorted(order.items.all(), key=lambda item: item.pk)
    card_types = {item.card_type for item in items}
    recipients = sorted(order.recipients.all(), key=lambda row: row.pk)
    individual = [row for row in recipients if row.profile_configuration != "SHARED"]
    groups = []
    for index, item in enumerate(items):
        if item.profile_configuration == "SHARED":
            rows = [row for row in recipients if row.profile_configuration == "SHARED" and row.shared_group == str(index)]
        else:
            rows, individual = individual[:item.qty], individual[item.qty:]
        valid = len(rows) == item.qty and all(
            recipient_card_type(row, item_card_types=card_types) == item.card_type
            and row.profile_configuration == item.profile_configuration
            and row.repeat_source_id == item.repeat_source_id
            for row in rows
        )
        if item.profile_configuration == "SHARED":
            valid = valid and len({(row.user_id, row.profile_id, row.email.strip().lower()) for row in rows}) == 1
        groups.append((item, rows, valid))
    covered = {row.pk for _, rows, _ in groups for row in rows}
    if covered != {row.pk for row in recipients}:
        groups = [(item, rows, False) for item, rows, _ in groups]
    return groups


def valid_assignment(row, card_type):
    card = row.assigned_card
    return bool(card and row.user_id and card.user_id == row.user_id and card.card_type == card_type)


def review_partitions(item, rows, valid):
    if not valid or item.card_type != NfcCard.CardType.REVIEW or not rows:
        return []
    return [rows] if item.profile_configuration == "SHARED" else [[row] for row in rows]


def profile_url(profile):
    return profile.public_url if profile else None


def card_details(card, *, order, recipient=None, review_anchor=None):
    profile = ((recipient.profile if recipient else None) or getattr(card.user, "profile", None)) if card.card_type in DIGITAL_CARD_TYPES else None
    details = {
        "id": card.pk, "uid": card.uid, "serial_number": card.serial_number,
        "status": card.status, "programmed_at": card.programmed_at,
        "programming_url": card.programming_url,
        "recipient_name": recipient.name if recipient else card.user.full_name,
        "profile_id": profile.pk if profile else None,
        "profile_url": profile_url(profile), "profile_path": profile.public_url_path if profile else None,
        "order_id": order.pk if order else None, "order_number": order.order_number if order else None,
        "card_type": card.card_type,
        "configuration": recipient.profile_configuration if recipient else "INDIVIDUAL",
        "review_group": None,
    }
    if order and order.replacement_for_id:
        details["replaces_card_id"] = order.replacement_for_id
    if card.card_type == NfcCard.CardType.REVIEW:
        from .review_groups import review_card_is_active, review_card_unavailable, review_programming_ready, saved_review_destination

        group_id, business, url = None, "", ""
        if review_anchor:
            group_id, business, url = str(review_anchor.pk), review_anchor.review_business_name, review_anchor.review_url
        elif recipient is None or (order and order.replacement_for_id and not recipient.repeat_source_id):
            group_id = f"legacy:{card.user_id}"
            legacy_profile = getattr(card.user, "profile", None)
            if legacy_profile:
                business, url = legacy_profile.google_review_business_name, legacy_profile.google_review_url
        destination = saved_review_destination(url)
        unavailable = review_card_unavailable(card, destination)
        can_confirm = bool(order and review_programming_ready(card, destination, details["programming_url"]))
        details.update(
            review_group=group_id,
            configuration=("EXISTING" if recipient.repeat_source_id and not order.replacement_for_id else review_anchor.profile_configuration) if review_anchor else "LEGACY",
            business_name=business,
            review_destination=destination,
            review_unavailable=unavailable,
            can_confirm_programming=can_confirm,
            requires_readback=can_confirm and not review_card_is_active(card),
        )
    return details


def order_fulfilment(order, *, review_group_id=None, eligible=True):
    from .review_groups import review_groups_from_orders, saved_review_destination
    from orders.replacements import replacement_order_details

    groups = []
    item_groups = item_recipient_groups(order)
    legacy = not list(order.recipients.all()) and len(item_groups) == 1 and item_groups[0][0].qty == 1
    review_anchors = {
        row.pk: group["anchor"]
        for group in review_groups_from_orders([order] if eligible else [])
        for row in group["members"]
    }
    for item, rows, valid in item_groups:
        if item.card_type == "REVIEW" and item.repeat_source_id:
            valid = valid and all(row.pk in review_anchors for row in rows)
        if review_group_id is not None:
            rows = [row for row in rows if row.pk in review_anchors and review_anchors[row.pk].pk == review_group_id]
            if not rows:
                continue
        purchased = len(rows) if review_group_id is not None else item.qty
        slots = []
        for row in rows:
            anchor = review_anchors.get(row.pk)
            assigned = valid_assignment(row, item.card_type)
            profile_valid = item.card_type not in DIGITAL_CARD_TYPES or bool(
                row.profile_id and row.user_id and row.profile.user_id == row.user_id
            )
            slots.append({
                "id": row.pk, "name": row.name, "email": row.email, "user_id": row.user_id,
                "profile_id": row.profile_id if item.card_type in DIGITAL_CARD_TYPES else None, "profile_url": profile_url(row.profile) if item.card_type in DIGITAL_CARD_TYPES else None,
                "profile_path": row.profile.public_url_path if row.profile_id and item.card_type in DIGITAL_CARD_TYPES else None,
                "review_group_id": anchor.pk if anchor else None,
                **({"business_name": anchor.review_business_name, "review_destination": saved_review_destination(anchor.review_url)} if anchor else {}),
                "assignable": valid and profile_valid and bool(row.user_id) and row.assigned_card_id is None,
                "card": card_details(row.assigned_card, order=order, recipient=row, review_anchor=anchor) if assigned else None,
            })
        if legacy:
            card = order.assigned_card
            if card and card.user_id == order.customer_id and card.card_type == item.card_type:
                slots.append({"id": 0, "name": order.customer.full_name, "email": order.customer.email,
                              "user_id": order.customer_id, "profile_id": None, "profile_url": None,
                              "profile_path": None, "assignable": False,
                              "card": card_details(card, order=order)})
        assigned = sum(slot["card"] is not None for slot in slots)
        programmed = sum(bool(slot["card"] and slot["card"]["programmed_at"]) for slot in slots)
        groups.append({
            "id": item.pk, "product_name": item.name, "card_type": item.card_type,
            "color": item.color, "configuration": "EXISTING" if item.repeat_source_id and not order.replacement_for_id else item.profile_configuration,
            "purchased": purchased, "assigned": assigned, "remaining": purchased - assigned,
            "programmed": programmed, "programming_remaining": assigned - programmed,
            "digital_profiles": len({row.profile_id or (row.email.strip().lower()) for row in rows}) if item.card_type in DIGITAL_CARD_TYPES else 0,
            "review_destinations": (1 if item.profile_configuration == "SHARED" else purchased) if item.card_type == "REVIEW" and not order.replacement_for_id else 0,
            "valid": valid, "slots": slots,
        })
    return {
        "id": order.pk, "order_number": order.order_number,
        "purchaser": order.purchaser_name or order.customer.full_name,
        "placed_at": order.placed_at, "payment_status": order.payment_status,
        "status": order.status, "groups": groups,
        "replacement": replacement_order_details(order),
        **{key: sum(group[key] for group in groups) for key in ("purchased", "assigned", "remaining", "programmed", "programming_remaining")},
    }


def profile_fulfilments(profiles):
    """Batch profile counts without multiplying quantities through SQL joins."""
    profiles = list(profiles)
    by_user = {profile.user_id: profile for profile in profiles}
    result = {profile.pk: {"purchased": 0, "assigned": 0, "remaining": 0, "programmed": 0,
                           "configurations": [], "orders": [], "cards": [], "public_url": profile_url(profile)} for profile in profiles}
    orders = paid_orders().filter(Q(recipients__user_id__in=by_user) | Q(customer_id__in=by_user)).distinct()
    for order in fulfilment_orders(orders):
        for item, rows, valid in item_recipient_groups(order):
            if item.card_type not in DIGITAL_CARD_TYPES or not valid:
                continue
            for user_id in {row.user_id for row in rows} & by_user.keys():
                profile = by_user[user_id]
                owned = [row for row in rows if row.user_id == user_id and row.profile_id in (None, profile.pk)]
                if not owned:
                    continue
                cards = [card_details(row.assigned_card, order=order, recipient=row) for row in owned if valid_assignment(row, item.card_type)]
                data = result[profile.pk]
                configuration = "EXISTING" if item.repeat_source_id and not order.replacement_for_id else item.profile_configuration
                if configuration not in data["configurations"]:
                    data["configurations"].append(configuration)
                entry = {"id": order.pk, "order_number": order.order_number, "item_id": item.pk,
                         "product_name": item.name, "configuration": configuration,
                         "purchased": len(owned), "assigned": len(cards), "remaining": len(owned) - len(cards),
                         "recipient_id": next((row.pk for row in owned if row.assigned_card_id is None), owned[0].pk)}
                data["orders"].append(entry)
                data["cards"].extend(cards)
                for key in ("purchased", "assigned", "remaining"):
                    data[key] += entry[key]
                data["programmed"] += sum(bool(card["programmed_at"]) for card in cards)
        # Preserve unambiguous, single-card historical orders with no slots.
        if not list(order.recipients.all()) and order.customer_id in by_user:
            items = list(order.items.all())
            if len(items) == 1 and items[0].qty == 1 and items[0].card_type in DIGITAL_CARD_TYPES:
                profile = by_user[order.customer_id]
                data = result[profile.pk]
                card = order.assigned_card
                assigned = int(bool(card and card.user_id == profile.user_id and card.card_type == items[0].card_type))
                entry = {"id": order.pk, "order_number": order.order_number, "item_id": items[0].pk,
                         "product_name": items[0].name, "configuration": "INDIVIDUAL", "purchased": 1,
                         "assigned": assigned, "remaining": 1 - assigned, "recipient_id": None}
                data["orders"].append(entry)
                if "INDIVIDUAL" not in data["configurations"]:
                    data["configurations"].append("INDIVIDUAL")
                for key in ("purchased", "assigned", "remaining"):
                    data[key] += entry[key]
                if assigned:
                    data["cards"].append(card_details(card, order=order))
                    data["programmed"] += int(bool(card.programmed_at))
    return result
