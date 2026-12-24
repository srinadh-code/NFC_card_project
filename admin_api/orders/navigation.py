from common.card_products import CARD_TYPES, DIGITAL_CARD_TYPES, REVIEW_CARD_TYPE
from nfc_cards.fulfilment import item_recipient_groups, review_partitions, valid_assignment
from nfc_cards.review_groups import review_groups_from_orders
from orders.models import OrderRecipient

from .queries import PurchaseConfiguration as Configuration


def _repeat_sources(orders):
    sources = {}
    for order in orders:
        if order.purchase_configuration == Configuration.EXISTING_PROFILE:
            # These first hops are joined by the order's existing prefetches.
            for record in (*order.items.all(), *order.recipients.all()):
                if record.repeat_source_id:
                    sources[record.repeat_source_id] = record.repeat_source
    frontier = sources.values()
    while frontier:
        parent_ids = {row.repeat_source_id for row in frontier if row.repeat_source_id} - sources.keys()
        if not parent_ids:
            break
        parents = OrderRecipient.objects.select_related("order").in_bulk(parent_ids)
        sources.update(parents)
        frontier = parents.values()
    return sources


def _original_orders(order, sources):
    targets = {}
    source_ids = dict.fromkeys(row.repeat_source_id for row in (*order.items.all(), *order.recipients.all()) if row.repeat_source_id)
    for source_id in source_ids:
        seen = set()
        profile_id = None
        while source_id and source_id not in seen:
            seen.add(source_id)
            source = sources.get(source_id)
            if (source is None or source.order_id == order.pk or source.order.customer_id != order.customer_id
                    or (source.profile_id and profile_id and source.profile_id != profile_id)):
                break
            profile_id = profile_id or source.profile_id
            source_id = source.repeat_source_id
            if source_id is None:
                targets[source.order_id] = {"kind": "order", "id": source.order_id, "label": source.order.order_number}
    return list(targets.values())


def _profile_targets(order):
    mode = "SHARED" if order.purchase_configuration == Configuration.SHARED_PROFILE else "INDIVIDUAL"
    digital_only = all(item.card_type in DIGITAL_CARD_TYPES for item in order.items.all())
    return list({
        row.profile_id: {"kind": "profile", "id": row.profile_id, "label": f"@{row.profile.username}"}
        for row in order.recipients.all()
        if row.profile_id and row.user_id and row.profile.user_id == row.user_id
        and (row.card_type in DIGITAL_CARD_TYPES or (not row.card_type and digital_only))
        and row.profile_configuration == mode and (not row.repeat_source_id or order.replacement_for_id)
    }.values())


def _review_targets(order):
    # Unknown historical product assignments cannot identify a Review group.
    # Verified product types also let the fulfilment matcher use prefetched data.
    if any(row.card_type not in CARD_TYPES for row in order.recipients.all()):
        return []
    targets = []
    for item, rows, valid in item_recipient_groups(order):
        for members in review_partitions(item, rows, valid):
            anchor = members[0]
            eligible = order.review_inventory_eligible and anchor.user_id is not None
            inventory_group = (
                f"review:{anchor.pk}" if eligible
                and any(valid_assignment(row, REVIEW_CARD_TYPE) for row in members) else None
            )
            targets.append({"kind": "review", "id": anchor.pk, "label": f"{anchor.name} · #{anchor.pk}",
                            "recipient_ids": [row.pk for row in members], "inventory_group": inventory_group,
                            "review_group_id": anchor.pk if eligible else None})
    return targets


def order_navigation(orders):
    sources = _repeat_sources(orders)
    repeat_review_targets = {}
    for group in review_groups_from_orders([
        order for order in orders if order.review_inventory_eligible and (
            order.purchase_configuration == Configuration.EXISTING_REVIEW or (order.replacement_for_id and
            order.purchase_configuration in (Configuration.INDIVIDUAL_REVIEW, Configuration.SHARED_REVIEW)))
    ]):
        anchor = group["anchor"]
        repeat_review_targets.setdefault(group["order"].pk, {})[anchor.pk] = {
            "kind": "review", "id": anchor.pk, "label": f"{anchor.review_business_name or anchor.name} · #{anchor.pk}",
            "recipient_ids": [row.pk for row in group["members"]], "review_group_id": anchor.pk,
            "inventory_group": f"review:{anchor.pk}",
        }
    targets = {}
    for order in orders:
        configuration = order.purchase_configuration
        if configuration == Configuration.EXISTING_PROFILE:
            targets[order.pk] = _original_orders(order, sources)
        elif configuration in (Configuration.INDIVIDUAL_PROFILE, Configuration.SHARED_PROFILE):
            targets[order.pk] = _profile_targets(order)
        elif configuration in (Configuration.INDIVIDUAL_REVIEW, Configuration.SHARED_REVIEW):
            targets[order.pk] = list(repeat_review_targets.get(order.pk, {}).values()) if order.replacement_for_id else _review_targets(order)
        elif configuration == Configuration.EXISTING_REVIEW:
            targets[order.pk] = list(repeat_review_targets.get(order.pk, {}).values())
        else:
            targets[order.pk] = []
    return targets
