from decimal import Decimal

from rest_framework import serializers

from nfc_cards.models import NfcCard

from .models import Order, OrderItem

TRACKING_LABELS = ["Order Placed", "Order Confirmed", "Shipped", "Out for Delivery", "Delivered"]
STEP_FIELDS = ["placed_at", "confirmed_at", "shipped_at", "out_for_delivery_at", "delivered_at"]

# Preserve the existing public identifier while sharing physical inventory
# choices with orders; Review is a separate product using the same workflow.
GOOGLE_REVIEW_CARD_TYPE = NfcCard.CardType.REVIEW

ORDER_ITEM_CARD_TYPE_CHOICES = list(NfcCard.CardType.choices)


class OrderItemSerializer(serializers.ModelSerializer):
    previous_order = serializers.CharField(source="repeat_source.order.order_number", read_only=True, default=None)
    class Meta:
        model = OrderItem
        fields = [
            "product_id",
            "name",
            "card_type",
            "profile_configuration",
            "repeat_source_id",
            "previous_order",
            "color",
            "qty",
            "pricing_tier",
            "price",
            "original_price",
            "discount_type",
            "discount_value",
            "discount_amount",
            "promo_code_used",
        ]
        read_only_fields = fields


def compute_tracking(order):
    """The single source of truth for an order's step-by-step tracking
    timeline — shared by OrderSerializer (customer/admin) and
    PublicOrderTrackingSerializer (the unauthenticated /track-order page)
    so both ever read from the same real columns, never a second
    parallel status system."""
    cancelled = order.status == Order.Status.CANCELLED
    steps = []
    for i, (field, label) in enumerate(zip(STEP_FIELDS, TRACKING_LABELS)):
        if cancelled:
            done = i == 0
            date = order.placed_at if done else None
        else:
            date = getattr(order, field)
            done = date is not None
        steps.append({"label": label, "date": date, "done": done})
    return steps


class OrderSerializer(serializers.ModelSerializer):
    """Canonical order representation for the customer who owns it — same
    shape admin_api.orders.AdminOrderSerializer exposes to admins, since a
    customer's own order carries nothing they shouldn't already see."""

    customer_id = serializers.IntegerField(read_only=True)
    customer_name = serializers.SerializerMethodField()
    customer_email = serializers.SerializerMethodField()
    customer_phone = serializers.SerializerMethodField()
    items = OrderItemSerializer(many=True, read_only=True)
    recipients = serializers.SerializerMethodField()
    total = serializers.DecimalField(max_digits=10, decimal_places=2, read_only=True)
    subtotal = serializers.SerializerMethodField()
    # Promotional-offer discount only (per-item, from the Announcement/Offer
    # system) — unchanged in meaning from before the first-order discount
    # existed. `total_discount` below is the one that includes both layers.
    discount_total = serializers.SerializerMethodField()
    total_discount = serializers.SerializerMethodField()
    address = serializers.SerializerMethodField()
    tracking = serializers.SerializerMethodField()
    assigned_card_id = serializers.IntegerField(read_only=True)
    replacement = serializers.SerializerMethodField()

    class Meta:
        model = Order
        fields = [
            "id",
            "order_number",
            "customer_id",
            "customer_name",
            "customer_email",
            "customer_phone",
            "items",
            "recipients",
            "amount",
            "subtotal",
            "discount_total",
            "first_order_discount_percentage",
            "first_order_discount_amount",
            "total_discount",
            "shipping",
            "total",
            "payment_method",
            "payment_status",
            "status",
            "address",
            "tracking",
            "tracking_token",
            "assigned_card_id",
            "replacement",
            "delivery_phone",
            "placed_at",
        ]
        read_only_fields = fields

    def get_replacement(self, obj):
        from .replacements import replacement_order_details

        return replacement_order_details(obj)

    def get_customer_name(self, obj):
        return obj.purchaser_name or obj.customer.full_name

    def get_customer_email(self, obj):
        return obj.purchaser_email or obj.customer.email

    def get_customer_phone(self, obj):
        return obj.purchaser_phone or obj.customer.phone

    def get_recipients(self, obj):
        # Reuse the recipient representation shown in Admin Purchasers.
        # Import here because the admin serializer also imports order-item
        # choices from this module. The parent order is already owner-scoped.
        from admin_api.orders.serializers import OrderRecipientSerializer

        return OrderRecipientSerializer(obj.recipients.all(), many=True).data

    def get_subtotal(self, obj):
        # The pre-discount total — original_price falls back to the paid
        # price itself for a line with no offer applied (original_price is
        # only ever null for those), so this is always "what it would have
        # cost with nothing discounted, before either discount layer".
        return sum(((item.original_price or item.price) * item.qty for item in obj.items.all()), Decimal("0.00"))

    def get_discount_total(self, obj):
        return sum((((item.discount_amount or Decimal("0.00")) * item.qty) for item in obj.items.all()), Decimal("0.00"))

    def get_total_discount(self, obj):
        return self.get_discount_total(obj) + (obj.first_order_discount_amount or Decimal("0.00"))

    def get_address(self, obj):
        return {
            "line1": obj.shipping_line1,
            "city": obj.shipping_city,
            "state": obj.shipping_state,
            "pincode": obj.shipping_pincode,
            "country": obj.shipping_country,
            "phone": obj.delivery_phone,
        }

    def get_tracking(self, obj):
        return compute_tracking(obj)


def mask_customer_name(full_name):
    """First name + last-initial ("Kavya Jampala" -> "Kavya J.") — enough
    for the actual customer to recognize their own order on the fully
    public, unauthenticated tracking page, without handing a stranger who
    only guessed/knows the numeric Order ID a complete real name."""
    name = (full_name or "").strip()
    if not name:
        return "Customer"
    parts = name.split()
    if len(parts) == 1:
        return parts[0]
    return f"{parts[0]} {parts[-1][0]}."


class PublicOrderTrackingSerializer(serializers.ModelSerializer):
    """Safe, public-facing order representation for the unauthenticated
    /track-order page — deliberately a much smaller field set than
    OrderSerializer: no email, phone, exact street address, payment
    method, or internal card-assignment id. Just enough for a visitor who
    supplies a real Order ID to confirm it's theirs and see its shipment
    progress."""

    customer_name = serializers.SerializerMethodField()
    items = OrderItemSerializer(many=True, read_only=True)
    total = serializers.DecimalField(max_digits=10, decimal_places=2, read_only=True)
    address = serializers.SerializerMethodField()
    tracking = serializers.SerializerMethodField()

    class Meta:
        model = Order
        # Deliberately no "id" here — the internal numeric primary key is
        # never surfaced on the public tracking page, only order_number
        # (see Order.generate_order_number in models.py). Also no
        # payment_method/assigned_card_id, unlike OrderSerializer.
        fields = [
            "order_number",
            "customer_name",
            "items",
            "amount",
            "shipping",
            "total",
            "payment_status",
            "status",
            "address",
            "tracking",
            "placed_at",
        ]
        read_only_fields = fields

    def get_customer_name(self, obj):
        return mask_customer_name(obj.customer.full_name)

    def get_address(self, obj):
        # City/state/pincode only — never the exact street line, since
        # this endpoint requires no proof of ownership beyond the Order ID.
        return {
            "city": obj.shipping_city,
            "state": obj.shipping_state,
            "pincode": obj.shipping_pincode,
            "country": obj.shipping_country,
        }

    def get_tracking(self, obj):
        return compute_tracking(obj)


class OrderTrackingByTokenSerializer(OrderSerializer):
    """Anonymous, token-authenticated Track Order lookup — the counterpart
    to PublicOrderTrackingSerializer above, used by
    OrderTrackingByTokenView (customer/orders/track/?order=&token=) rather
    than the order_number-based public /track-order page. Subclasses
    OrderSerializer purely to reuse its real get_tracking() unchanged (same
    5-step timeline, same honest CANCELLED-order handling) — Meta.fields is
    trimmed to drop everything unsafe for an unauthenticated request:
    customer name/email/phone, items, and the shipping address are all
    excluded here, even though the parent class still declares them."""

    order_number = serializers.SerializerMethodField()

    class Meta(OrderSerializer.Meta):
        fields = ["order_number", "status", "tracking", "placed_at", "updated_at"]
        read_only_fields = fields

    def get_order_number(self, obj):
        return f"ORD{obj.pk:06d}"


class CustomerOrderCreateSerializer(serializers.Serializer):
    """Self-service checkout — the customer places and owns this order
    directly (unlike AdminOrderCreateSerializer, which is an admin entering
    an offline order on someone else's behalf). This route creates unpaid
    COD orders; online payments use the separate verified checkout flow.

    Deliberately takes NO `items` field — the client used to send its own
    cart lines directly, which meant trusting whatever product/price a
    request claimed. Order items are now built by the view from the
    customer's own server-side cart (customer_management.customer_cart),
    or an explicit existing_profile_purchase validated against their eligible
    profiles and priced from the catalog — see CustomerOrderListCreateView.post.

    `address_id` selects one of the customer's own saved
    customer_addresses.CustomerAddress rows — its fields are copied (never
    live-referenced) into the new Order's shipping_* columns at creation
    time by the view (see orders.services.compose_shipping_snapshot),
    exactly once.
    """

    # Generated client-side once per checkout attempt and resent unchanged
    # on every retry of that same attempt (double-click, network retry) —
    # lets the view recognize and no-op a duplicate instead of creating a
    # second order. Optional so existing callers (none currently omit it,
    # but the admin-created-order path is a separate serializer entirely)
    # aren't forced to supply one.
    idempotency_key = serializers.CharField(max_length=64, required=False, allow_blank=True, default="")
    # Retain the old field for compatibility, while ignoring all submitted
    # values. The current server shipping policy is free shipping.
    shipping = serializers.DecimalField(max_digits=10, decimal_places=2, read_only=True)
    payment_method = serializers.ChoiceField(choices=Order.PaymentMethod.choices)
    address_id = serializers.IntegerField()
    recipients = serializers.JSONField()
    purchaser_contact = serializers.JSONField(required=False)
    existing_profile_purchase = serializers.JSONField(required=False)

    def validate_address_id(self, value):
        from customer_management.customer_addresses.models import CustomerAddress

        request = self.context.get("request")
        owner = getattr(request, "user", None)
        if not CustomerAddress.objects.filter(pk=value, customer=owner).exists():
            raise serializers.ValidationError("Please select a valid delivery address.")
        return value
