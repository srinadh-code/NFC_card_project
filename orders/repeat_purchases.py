"""Authorization for additional cards; this never grants profile editing rights."""
from django.db import connection
from orders.models import Order, OrderRecipient, RepeatPurchaseConsent, Transaction
from common.card_products import DIGITAL_CARD_TYPES, REVIEW_CARD_TYPE, allocation_card_type, recipient_card_type


def validate_repeat_source(source_id, buyer_email, *, card_type=None, buyer_id=None):
    rows = OrderRecipient.objects.select_related("order__customer", "user", "profile")
    if buyer_id is not None:
        rows = rows.filter(order__customer_id=buyer_id)
    if connection.in_atomic_block:
        # Lock the source first; consent changes use the same lock order.
        rows = rows.select_for_update(of=("self",))
    source = rows.filter(pk=source_id, order__customer__email__iexact=buyer_email).first()
    if (source is None or source.order.payment_status != Order.PaymentStatus.PAID
            or source.order.status == Order.Status.CANCELLED
            or not Transaction.objects.filter(order=source.order, status="PAID").exists()
            or not source.user_id or not source.user.is_active or source.user.role != "CUSTOMER"):
        raise ValueError("This existing order is not available for this purchase.")
    source_type = recipient_card_type(source)
    if card_type is not None and allocation_card_type(source_type) != allocation_card_type(card_type):
        raise ValueError("The selected product does not match this existing order.")
    if source_type == REVIEW_CARD_TYPE:
        from nfc_cards.review_groups import original_review_anchors
        # The paid original order authorizes a reorder for its recorded recipient.
        # Review settings stay under that recipient's account.
        if source.pk not in original_review_anchors({source.pk}):
            raise ValueError("This existing Review group is not available for this purchase.")
        return source

    if source.profile_id and connection.in_atomic_block:
        from profiles.models import Profile
        source.profile = Profile.objects.select_for_update().get(pk=source.profile_id)
    if (source_type not in DIGITAL_CARD_TYPES or not source.profile_id
            or source.profile.user_id != source.user_id or source.profile.status != "ACTIVE"):
        raise ValueError("This existing profile is not available for this purchase.")
    if source.user_id != source.order.customer_id and not RepeatPurchaseConsent.objects.filter(
        source_order=source.order, profile=source.profile,
    ).exists():
        raise ValueError("The recipient must authorize additional card purchases first.")
    return source


def repeat_contact(source):
    contact = {"full_name": source.name, "email": source.user.email, "phone": source.phone or source.user.phone or "",
               "previous_order": source.order.order_number}
    if recipient_card_type(source) == REVIEW_CARD_TYPE:
        from nfc_cards.review_groups import saved_review_destination

        return {**contact, "review_group_id": source.pk, "profile_name": source.review_business_name or source.name,
                "business_name": source.review_business_name, "google_review_url": saved_review_destination(source.review_url) or ""}
    return {**contact, "profile_id": source.profile_id, "profile_name": source.profile.company or source.name}
