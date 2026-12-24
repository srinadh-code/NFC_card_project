"""Email identity and locking for new physical-card ownership assignments."""
from django.db.models.functions import Lower, Trim

from accounts.models import User
from common.card_products import DIGITAL_CARD_TYPES, allocation_card_type, recipient_card_type

from .models import NfcCard


def normalize_assignment_email(email):
    return (email or "").strip().lower()


def assignment_accounts(email):
    return User.objects.alias(_assignment_email=Lower(Trim("email"))).filter(
        _assignment_email=normalize_assignment_email(email)
    )


def assigned_card_emails(card_type=None):
    # Ownership counts in every status, including inactive, blocked and lost.
    cards = NfcCard.objects.filter(user__isnull=False)
    if card_type:
        cards = cards.filter(card_type__in=DIGITAL_CARD_TYPES) if allocation_card_type(card_type) == "CUSTOM" else cards.filter(card_type=card_type)
    return cards.annotate(
        _assignment_email=Lower(Trim("user__email"))
    ).values("_assignment_email")


def is_individual_review_slot(recipient):
    if recipient.profile_configuration != "INDIVIDUAL" or recipient.repeat_source_id:
        return False
    from .fulfilment import item_recipient_groups

    return any(
        row.pk == recipient.pk and row.user_id == recipient.user_id
        for item, rows, valid in item_recipient_groups(recipient.order)
        if valid and item.card_type == "REVIEW" and item.profile_configuration == "INDIVIDUAL"
        for row in rows
    )


def is_replacement_card(card):
    from orders.models import Order

    return Order.objects.filter(assigned_card=card, replacement_for__isnull=False).exists()


def needs_replacement_programming(card):
    return not card.programmed_at and is_replacement_card(card)


def ensure_card_assignment_available(customer, *, card=None, replacing_card_id=None, card_type=None, recipient=None):
    """Call inside the assignment transaction before creating ownership.

    Lock all accounts sharing the normalized email so concurrent assignments
    of different inventory cards serialize on the same identity. Unchanged
    ownership remains editable, including historical duplicate assignments.
    """
    product_type = card.card_type if card is not None else card_type
    if recipient is not None and recipient.order.replacement_for_id:
        from orders.replacements import replacement_target

        original = NfcCard.objects.select_for_update().get(pk=recipient.order.replacement_for_id)
        target = replacement_target(original, customer)
        if (original.status != NfcCard.Status.LOST or original.card_type != product_type
                or recipient.user_id != customer.pk or recipient.profile_id != (target.profile.pk if target.profile else None)
                or recipient.repeat_source_id != (target.source.pk if target.source else None)):
            raise ValueError("This replacement no longer matches the lost card's paid allocation.")
        return
    if recipient is not None and recipient.repeat_source_id:
        from orders.repeat_purchases import validate_repeat_source
        source = validate_repeat_source(recipient.repeat_source_id, recipient.order.customer.email,
                                        card_type=product_type, buyer_id=recipient.order.customer_id)
        if source.user_id != customer.pk or source.profile_id != recipient.profile_id:
            raise ValueError("The authorized recipient does not match this fulfilment slot.")
    email = normalize_assignment_email(customer.email)
    list(assignment_accounts(email).select_for_update().order_by("pk"))
    if card is not None and card.user_id and normalize_assignment_email(card.user.email) == email:
        return
    existing = NfcCard.objects.alias(_assignment_email=Lower(Trim("user__email"))).filter(_assignment_email=email)
    if product_type:
        existing = existing.filter(card_type__in=DIGITAL_CARD_TYPES) if allocation_card_type(product_type) == "CUSTOM" else existing.filter(card_type=product_type)
    if card is not None:
        existing = existing.exclude(pk=card.pk)
    if replacing_card_id is not None:
        existing = existing.exclude(pk=replacing_card_id)
    if recipient is not None and recipient.profile_configuration == "SHARED" and recipient.shared_group and recipient.user_id == customer.pk and recipient.assigned_card_id is None and product_type in (*DIGITAL_CARD_TYPES, "REVIEW"):
        from orders.models import Order, Transaction
        slots = recipient.order.recipients.filter(shared_group=recipient.shared_group, profile_configuration="SHARED")
        purchased = list(recipient.order.items.order_by("pk"))
        try:
            line = purchased[int(recipient.shared_group)]
        except (ValueError, IndexError):
            raise ValueError("Invalid shared fulfilment group.")
        if (line.profile_configuration == "SHARED" and line.card_type == product_type
                and line.repeat_source_id == recipient.repeat_source_id
                and not slots.exclude(repeat_source_id=recipient.repeat_source_id).exists()
                and slots.count() == line.qty and not slots.exclude(user=customer).exists()
                and recipient.order.payment_status == Order.PaymentStatus.PAID
                and recipient.order.status != Order.Status.CANCELLED
                and Transaction.objects.filter(order=recipient.order, status=Order.PaymentStatus.PAID).exists()):
            return
    if recipient is not None and recipient.profile_configuration == "SHARED":
        raise ValueError("This shared fulfilment group does not match the paid purchase.")
    if existing.exists():
        if recipient is not None and recipient.user_id == customer.pk and product_type == "REVIEW":
            from .fulfilment import paid_orders

            if is_individual_review_slot(recipient) and paid_orders().filter(pk=recipient.order_id).exists():
                return
        raise ValueError("This email already has an assigned NFC card for this product.")


def eligible_assignment_recipients(*, card_type, customer=None):
    """Paid, ledger-backed slots matching actual inventory, including old unambiguous orders."""
    from django.db.models import Exists, OuterRef
    from orders.models import Order, OrderRecipient, Transaction

    rows = OrderRecipient.objects.filter(
        order__payment_status=Order.PaymentStatus.PAID,
        assigned_card__isnull=True,
        user__isnull=False,
    ).exclude(order__status=Order.Status.CANCELLED).annotate(
        _paid_ledger=Exists(Transaction.objects.filter(order_id=OuterRef("order_id"), status=Order.PaymentStatus.PAID))
    ).filter(_paid_ledger=True).select_related("order", "user", "assigned_card").prefetch_related("order__items")
    if customer is not None:
        rows = rows.filter(user=customer)
    unavailable = set(assigned_card_emails(card_type).values_list("_assignment_email", flat=True))
    if card_type == "REVIEW":
        rows = rows.prefetch_related("order__recipients")
    return [
        row for row in rows.order_by("pk") if recipient_card_type(row) == card_type
        and (row.profile_configuration == "SHARED" or normalize_assignment_email(row.user.email) not in unavailable
             or (card_type == "REVIEW" and is_individual_review_slot(row)))
    ]


def assignment_recipient(customer, card_type, recipient_id=None, *, allow_replacement=True):
    rows = eligible_assignment_recipients(card_type=card_type, customer=customer)
    if not allow_replacement:
        rows = [row for row in rows if not row.order.replacement_for_id]
    if recipient_id is not None:
        rows = [row for row in rows if row.pk == recipient_id]
    if len(rows) != 1:
        raise ValueError("Choose an unassigned, paid recipient allocation matching this card product.")
    return rows[0]
