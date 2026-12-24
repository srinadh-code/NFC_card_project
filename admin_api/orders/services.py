# Order business rules kept out of the views — status transitions and card
# fulfilment both touch more than one field/model atomically, so they live
# here as plain functions the views call and wrap in a transaction.
from django.db import transaction
from django.utils import timezone
from common.card_products import recipient_card_type

from nfc_cards.models import NfcCard
from nfc_cards.assignment import ensure_card_assignment_available
from orders.models import Order, OrderRecipient, RecipientEmailAllocation, Transaction

STEP_FIELDS = ["placed_at", "confirmed_at", "shipped_at", "out_for_delivery_at", "delivered_at"]


def _reached_step(status):
    return {
        Order.Status.PENDING: 0,
        Order.Status.PROCESSING: 1,
        Order.Status.SHIPPED: 2,
        Order.Status.OUT_FOR_DELIVERY: 3,
        Order.Status.DELIVERED: 4,
        Order.Status.COMPLETED: 4,
        Order.Status.CANCELLED: 0,
    }[status]


@transaction.atomic
def apply_status_transition(order, new_status):
    """Moves `order` to `new_status`, stamping any newly-reached tracking
    step with now() while leaving already-reached ones untouched — mirrors
    the frontend's previous client-side `retrackOrder` behaviour exactly,
    just backed by real persisted timestamps instead of a recomputed array."""
    if order.status == Order.Status.CANCELLED:
        raise ValueError("Cannot change the status of a cancelled order.")

    # Every administration path must establish the same payment evidence,
    # including retries while the order is already Processing.
    if new_status == Order.Status.PROCESSING and (
        order.payment_status != Order.PaymentStatus.PAID
        or not Transaction.objects.filter(order=order, status=Order.PaymentStatus.PAID).exists()
    ):
        raise ValueError("This order has no successful payment yet, so it can't move to Processing.")

    update_fields = ["status", "updated_at"]
    if new_status != Order.Status.CANCELLED:
        reached = _reached_step(new_status)
        now = timezone.now()
        for i, field in enumerate(STEP_FIELDS):
            if i <= reached and getattr(order, field) is None:
                setattr(order, field, now)
                update_fields.append(field)

    order.status = new_status
    order.save(update_fields=update_fields)
    order.activation_result = None
    if new_status == Order.Status.PROCESSING:
        from accounts.onboarding import start_activation_for_order

        # The onboarding service owns claims and duplicate prevention. Calling
        # it for repeated saves also permits recovery of genuinely failed work.
        order.activation_result = start_activation_for_order(order)
    if new_status == Order.Status.CANCELLED:
        released_allocations = list(RecipientEmailAllocation.objects.filter(
            recipients__order=order,
            recipients__assigned_card__isnull=True,
        ).distinct())
        OrderRecipient.objects.filter(
            order=order,
            assigned_card__isnull=True,
            email_allocation__in=released_allocations,
        ).update(email_allocation=None)
        RecipientEmailAllocation.objects.filter(
            pk__in=[allocation.pk for allocation in released_allocations],
            recipients__isnull=True,
            reservations__isnull=True,
        ).delete()
    return order


@transaction.atomic
def assign_card_to_order(order, card, recipient_id=None, *, on_assigned=None):
    """Assign real inventory to one paid allocation, with locked ownership.

    Historical orders without recipient rows retain their original owner-based
    fulfilment. New single-card orders may omit recipient_id; bulk orders must
    identify the slot explicitly. Repeating the same assignment is a no-op.
    on_assigned receives the newly assigned card inside the transaction.
    """
    locked_order = Order.objects.select_for_update().get(pk=order.pk)
    if locked_order.status == Order.Status.CANCELLED:
        raise ValueError("Cannot assign a card to a cancelled order.")
    if locked_order.payment_status != Order.PaymentStatus.PAID or not Transaction.objects.filter(order=locked_order, status=Order.PaymentStatus.PAID).exists():
        raise ValueError("A successful payment is required before assigning cards.")
    card = NfcCard.objects.select_for_update().get(pk=card.pk)
    recipients = list(OrderRecipient.objects.select_for_update().filter(order=locked_order))
    recipient = None
    if recipients:
        if recipient_id is None and len(recipients) == 1:
            recipient = recipients[0]
        else:
            recipient = next((r for r in recipients if r.pk == recipient_id), None)
        if recipient is None:
            raise ValueError("Choose a recipient belonging to this order.")
        from nfc_cards.fulfilment import item_recipient_groups
        if not any(valid and any(row.pk == recipient.pk for row in rows)
                   for _, rows, valid in item_recipient_groups(locked_order)):
            raise ValueError("This recipient does not match the purchased fulfilment quantities.")
        if recipient.user_id is None:
            from accounts.onboarding import ensure_recipient_accounts
            ensure_recipient_accounts(locked_order)
            recipient.refresh_from_db()
        owner_id = recipient.user_id
        previous_id = recipient.assigned_card_id
    else:
        if recipient_id is not None:
            raise ValueError("This order has no matching recipient allocation.")
        owner_id = locked_order.customer_id
        previous_id = locked_order.assigned_card_id
    if previous_id == card.pk:
        if card.user_id != owner_id:
            raise ValueError("This card's owner conflicts with its allocation. Reconcile it before assignment.")
        order.assigned_card_id = locked_order.assigned_card_id
        return order
    expected_type = recipient_card_type(recipient) if recipient is not None else None
    if recipient is None:
        types = set(locked_order.items.values_list("card_type", flat=True))
        expected_type = types.pop() if len(types) == 1 else None
    if not expected_type or card.card_type != expected_type:
        raise ValueError("The inventory card must match the purchased recipient product.")
    if previous_id is not None and recipient is not None:
        raise ValueError("This recipient allocation already has a card.")
    if card.status != NfcCard.Status.UNASSIGNED or card.user_id is not None:
        raise ValueError("This card is not available for assignment.")
    if OrderRecipient.objects.filter(assigned_card=card).exists() or Order.objects.filter(assigned_card=card).exclude(pk=locked_order.pk).exists():
        raise ValueError("This card already fulfils another allocation.")
    owner = recipient.user if recipient is not None else locked_order.customer
    ensure_card_assignment_available(owner, card=card, replacing_card_id=previous_id, recipient=recipient)
    if previous_id is not None:
        previous = NfcCard.objects.select_for_update().get(pk=previous_id)
        if previous.status != NfcCard.Status.ASSIGNED:
            raise ValueError("An activated or unavailable card cannot be replaced here.")
        previous.user = None
        previous.status = NfcCard.Status.UNASSIGNED
        previous.assigned_on = None
        previous.save(update_fields=["user", "status", "assigned_on", "updated_at"])
    card.user_id = owner_id
    card.status = NfcCard.Status.ASSIGNED
    card.assigned_on = timezone.now()
    card_fields = ["user", "status", "assigned_on", "updated_at"]
    if locked_order.replacement_for_id:
        card.programmed_at = card.activated_on = None
        card_fields += ["programmed_at", "activated_on"]
    card.save(update_fields=card_fields)
    if recipient is not None:
        recipient.assigned_card = card
        recipient.save(update_fields=["assigned_card", "updated_at"])
    # Keep the existing one-card consumer contract, never point a bulk order
    # at just one of its several recipients' cards.
    if len(recipients) <= 1:
        locked_order.assigned_card = card
        locked_order.save(update_fields=["assigned_card", "updated_at"])
    order.assigned_card_id = locked_order.assigned_card_id
    if on_assigned is not None:
        on_assigned(card)
    return order
