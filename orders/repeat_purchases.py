"""Authorization for additional cards; this never grants profile editing rights."""
from django.db import connection
from orders.models import Order, OrderRecipient, RepeatPurchaseConsent, Transaction
from common.card_products import DIGITAL_CARD_TYPES, recipient_card_type


def validate_repeat_source(source_id, buyer_email):
    rows = OrderRecipient.objects.select_related("order__customer", "user", "profile")
    if connection.in_atomic_block:
        # Lock the source first; consent changes use the same lock order.
        rows = rows.select_for_update(of=("self",))
    source = rows.filter(pk=source_id, order__customer__email__iexact=buyer_email).first()
    if source is not None and source.profile_id and connection.in_atomic_block:
        from profiles.models import Profile
        source.profile = Profile.objects.select_for_update().get(pk=source.profile_id)
    if (source is None or source.order.payment_status != Order.PaymentStatus.PAID
            or source.order.status == Order.Status.CANCELLED
            or not Transaction.objects.filter(order=source.order, status="PAID").exists()
            or not source.user_id or not source.profile_id
            or source.profile.user_id != source.user_id or source.profile.status != "ACTIVE"
            or not source.user.is_active or source.user.role != "CUSTOMER"
            or recipient_card_type(source) not in DIGITAL_CARD_TYPES):
        raise ValueError("This existing profile is not available for this purchase.")
    if source.user_id != source.order.customer_id and not RepeatPurchaseConsent.objects.filter(
        source_order=source.order, profile=source.profile,
    ).exists():
        raise ValueError("The recipient must authorize additional card purchases first.")
    return source


def repeat_contact(source):
    return {"full_name": source.name, "email": source.user.email, "phone": source.phone or source.user.phone or "",
            "profile_id": source.profile_id, "profile_name": source.profile.company or source.name,
            "previous_order": source.order.order_number}
