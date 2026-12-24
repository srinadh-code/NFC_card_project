from common.templates import CARD_TYPE_TO_PLAN, DEFAULT_PLAN, PLAN_RANK, templates_for_plan
from common.card_products import recipient_card_type

from .models import Order, OrderRecipient


def compose_shipping_snapshot(address):
    """Flattens a customer_addresses.models.CustomerAddress's richer field
    set (line1/line2/landmark/locality/district) into the single
    shipping_line1 string Order actually has a column for — the same
    composition the checkout frontend used to do client-side (see
    Checkout.tsx's old buildShippingLine1) before addresses became a real,
    server-owned address book. Returns a dict ready to spread into
    Order.objects.create(...).

    This is the ONE moment a CustomerAddress's data is copied onto an
    Order — after this, the order's shipping_* columns are the sole,
    independent, immutable record of "where this order shipped to", never
    read from the address again. Editing or deleting the source
    CustomerAddress afterward has zero effect on any existing order.
    """
    line1_parts = [
        address.address_line1,
        address.address_line2,
        address.landmark,
        address.locality,
        f"Dist. {address.district}" if address.district else "",
    ]
    return {
        "shipping_line1": ", ".join(p.strip() for p in line1_parts if p and p.strip()),
        "shipping_city": address.city,
        "shipping_state": address.state,
        "shipping_pincode": address.pincode,
        "shipping_country": address.country,
    }


def create_order_recipients(order, recipients, allocations, *, replacement=None):
    """Store one Review destination on the first slot of each purchased group."""
    OrderRecipient.objects.bulk_create([
        OrderRecipient(
            order=order, name=recipient["full_name"], email=recipient["email"],
            phone=recipient["phone"], card_type=recipient["card_type"], email_allocation=allocation,
            **({"user": order.customer, "profile": replacement.profile} if replacement else {}),
            profile_configuration=recipient["profile_configuration"],
            repeat_source_id=recipient.get("repeat_source_id"), shared_group=recipient["shared_group"],
            review_business_name=recipient.get("business_name", "") if index == 0 else "",
            review_url=recipient.get("google_review_url", "") if index == 0 else "",
        )
        for recipient, allocation in zip(recipients, allocations)
        for index in range(recipient["quantity"])
    ])


def resolve_customer_plan(user):
    """Resolve the recipient's product entitlement, independently of buyer.

    Owned inventory preserves legacy assignments. Paid recipient snapshots
    cover individual/shared/repeat purchases before physical assignment.
    Only historical orders without recipients use purchaser ownership.
    Activation and deactivation do not change the purchased product tier.
    """
    if user is None or not getattr(user, "is_authenticated", False):
        return DEFAULT_PLAN

    from nfc_cards.models import NfcCard

    card_types = set(NfcCard.objects.filter(user=user).values_list("card_type", flat=True))
    recipients = OrderRecipient.objects.filter(
        user=user, order__payment_status=Order.PaymentStatus.PAID,
    ).exclude(order__status=Order.Status.CANCELLED).select_related(
        "order", "assigned_card",
    ).prefetch_related("order__items")
    card_types.update(recipient_card_type(recipient) for recipient in recipients)
    card_types.update(
        Order.objects.filter(customer=user, payment_status=Order.PaymentStatus.PAID, recipients__isnull=True)
        .exclude(status=Order.Status.CANCELLED)
        .values_list("items__card_type", flat=True)
        .distinct()
    )
    plans = {CARD_TYPE_TO_PLAN.get(ct, DEFAULT_PLAN) for ct in card_types if ct}
    if not plans:
        return DEFAULT_PLAN
    return max(plans, key=lambda p: PLAN_RANK.get(p, 0))


def get_allowed_templates(user):
    """Single authority for both available_templates and save validation."""
    return templates_for_plan(resolve_customer_plan(user))
