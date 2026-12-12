"""Review destinations scoped to existing, verified physical fulfilment groups."""
from orders.models import OrderRecipient
from .fulfilment import fulfilment_orders, item_recipient_groups, paid_orders


def review_groups(user_id=None, order_id=None):
    orders = paid_orders().filter(items__card_type="REVIEW")
    if user_id is not None:
        orders = orders.filter(recipients__user_id=user_id)
    if order_id is not None:
        orders = orders.filter(pk=order_id)
    groups = []
    for order in fulfilment_orders(orders.distinct()):
        for item, rows, valid in item_recipient_groups(order):
            if not valid or item.card_type != "REVIEW":
                continue
            partitions = [rows] if item.profile_configuration == "SHARED" else [[row] for row in rows]
            for members in partitions:
                anchor = members[0]
                if not anchor.user_id or (user_id is not None and anchor.user_id != user_id):
                    continue
                groups.append({"anchor": anchor, "members": members, "item": item, "order": order})
    return groups


def card_review_group(card):
    """None means legacy; invalid recorded assignments fail closed instead of falling back."""
    row = OrderRecipient.objects.filter(assigned_card_id=card.pk).first()
    if row is None:
        return None
    for group in review_groups(user_id=card.user_id, order_id=row.order_id):
        if any(member.pk == row.pk and member.user_id == card.user_id for member in group["members"]):
            return group
    raise ValueError("Invalid Review ownership group.")
