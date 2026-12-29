"""Existing card identifiers and the two independent ownership categories."""

DIGITAL_CARD_TYPE = "CUSTOM"
REVIEW_CARD_TYPE = "REVIEW"
DIGITAL_CARD_NAME = "NFC Digital Business Card"
REVIEW_CARD_NAME = "NFC Google Review Card"
DIGITAL_CARD_TYPES = ("CUSTOM", "WOODEN")
CARD_TYPES = (*DIGITAL_CARD_TYPES, REVIEW_CARD_TYPE)


def allocation_card_type(card_type):
    """Wooden and Custom share one digital allocation; Review is separate."""
    if card_type == REVIEW_CARD_TYPE:
        return REVIEW_CARD_TYPE
    if card_type in DIGITAL_CARD_TYPES:
        return DIGITAL_CARD_TYPE
    return ""


def recipient_card_type(recipient, *, item_card_types=None):
    """Resolve a historical slot only when its product is unambiguous.

    Never guess a product from the purchaser's identity or rewrite an old
    mixed-product order. New allocations carry their own immutable type.
    """
    if recipient.card_type in CARD_TYPES:
        return recipient.card_type
    types = item_card_types if item_card_types is not None else set(recipient.order.items.values_list("card_type", flat=True))
    if len(types) == 1:
        card_type = next(iter(types))
        return card_type if card_type in CARD_TYPES else ""
    if recipient.assigned_card_id:
        card_type = recipient.assigned_card.card_type
        if card_type in CARD_TYPES and (not types or card_type in types):
            return card_type
    return ""


def recipient_product_slots(lines):
    """Expand server-owned line snapshots in the existing recipient order."""
    slots = []
    physical_count = 0
    for group_index, line in enumerate(lines):
        if isinstance(line, dict):
            card_type, product_id, qty = line.get("card_type"), line.get("product_id"), line.get("qty", 0)
        else:
            card_type, product_id, qty = line.card_type, line.product_id, line.qty
        mode = line.get("profile_configuration", "INDIVIDUAL") if isinstance(line, dict) else getattr(line, "profile_configuration", "INDIVIDUAL")
        physical_count += qty if type(qty) is int else 11
        if mode not in ("INDIVIDUAL", "SHARED") or (mode == "SHARED" and card_type not in CARD_TYPES):
            raise ValueError("Invalid profile configuration.")
        if card_type not in CARD_TYPES or type(qty) is not int or not 1 <= qty <= 10 or physical_count > 10:
            raise ValueError("The purchased card product could not be identified.")
        repeat_source_id = line.get("repeat_source_id") if isinstance(line, dict) else getattr(line, "repeat_source_id", None)
        slots.extend({"repeat_source_id": repeat_source_id,"card_type": card_type, "product_id": product_id,
                      "profile_configuration": mode, "quantity": qty if mode == "SHARED" else 1,
                      "shared_group": str(group_index) if mode == "SHARED" else ""}
                     for _ in range(1 if mode == "SHARED" else qty))
    return slots
