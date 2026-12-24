"""Server-priced, authorized selection for an additional-card purchase.

The cart below is unsaved: quoting or paying for this selection never writes
to the purchaser's normal shopping cart.
"""
from collections.abc import Mapping

from django.utils import timezone
from rest_framework import serializers

from common.card_products import allocation_card_type, recipient_card_type
from common.discounts import get_catalog_product, find_eligible_offer
from customer_management.customer_cart.models import Cart, CartItem
from customer_management.customer_cart.serializers import CardQuantityField
from orders.repeat_purchases import validate_repeat_source


class RepeatCheckoutSelection(serializers.Serializer):
    promo_code = serializers.CharField(max_length=50, required=False, allow_blank=True, default="")
    offer_id = serializers.IntegerField(min_value=1, required=False, allow_null=True, default=None)


class AdditionalCardSelection(RepeatCheckoutSelection):
    source_id = serializers.IntegerField(min_value=1)
    product_id = serializers.CharField(max_length=40)
    qty = CardQuantityField(min_value=1, max_value=10)


class ReplacementSelection(RepeatCheckoutSelection):
    replacement_card_id = serializers.IntegerField(min_value=1, max_value=2**63 - 1)
    qty = CardQuantityField(min_value=1, max_value=1, default=1)


def selected_repeat_cart(user, selection):
    replacing = isinstance(selection, Mapping) and "replacement_card_id" in selection
    data = (ReplacementSelection if replacing else AdditionalCardSelection)(data=selection)
    data.is_valid(raise_exception=True)
    values = data.validated_data
    target = None
    if replacing:
        from orders.replacements import select_replacement

        try:
            target = select_replacement(values["replacement_card_id"], user)
        except ValueError as exc:
            raise serializers.ValidationError({"replacement_card_id": [str(exc)]}) from exc
        source = target.source
        product = get_catalog_product(target.card.card_type, target.item.product_id)
        product_matches = product and product.card_type == target.card.card_type
    else:
        try:
            source = validate_repeat_source(values["source_id"], user.email, buyer_id=user.pk)
        except ValueError as exc:
            raise serializers.ValidationError({"source_id": [str(exc)]}) from exc
        product = get_catalog_product(None, values["product_id"])
        product_matches = product and allocation_card_type(product.card_type) == allocation_card_type(recipient_card_type(source))
    if not product_matches:
        raise serializers.ValidationError({"product_id": ["Choose an available product matching the existing order."]})
    if values["promo_code"] and not find_eligible_offer(product.card_type, promo_code=values["promo_code"], customer=user):
        raise serializers.ValidationError({"promo_code": ["Invalid or expired promo code."]})
    if values["offer_id"]:
        offer = find_eligible_offer(product.card_type, customer=user, selected_offer_id=values["offer_id"])
        if offer is None or offer.pk != values["offer_id"]:
            raise serializers.ValidationError({"offer_id": ["This offer is no longer available."]})
    cart = Cart(id=0, customer=user, promo_code=values["promo_code"], applied_offer_id=values["offer_id"], updated_at=timezone.now())
    line = CartItem(id=1, cart=cart, repeat_source=source, product_id=product.product_id,
                    name=product.name, card_type=product.card_type,
                    profile_configuration=target.configuration if target else "SHARED",
                    color_name=product.color_name or "Standard", color_hex=product.color_hex,
                    qty=values["qty"], price=product.unit_price_for(values["qty"]), updated_at=timezone.now())
    line.existing_profile_purchase = True
    line.replacement_purchase = replacing
    cart.replacement_target = target
    cart._prefetched_objects_cache = {"items": [line]}
    return cart
