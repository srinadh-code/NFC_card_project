import re
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Prefetch
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.throttling import SimpleRateThrottle
from rest_framework.views import APIView
from rest_framework import serializers

from accounts import onboarding
from accounts.models import CustomerOnboarding, User
from payments.services import (
    CheckoutError,
    checkout_product_slots,
    claim_recipient_email,
    recipient_claim_order,
    validate_purchaser_contact,
    validate_recipients,
)

from admin_api.orders.services import apply_status_transition
from common.discounts import calculate_first_order_discount
from common.pagination import StandardPagination
from common.response import error, success

from customer_management.customer_addresses import pincode as pincode_service
from customer_management.customer_addresses.models import CustomerAddress
from customer_management.customer_cart.services import clear_cart, get_or_create_cart

from .models import Order, OrderItem, OrderRecipient, Transaction
from .pricing import ProductUnavailable, price_lines
from .serializers import (
    CustomerOrderCreateSerializer,
    OrderSerializer,
    OrderTrackingByTokenSerializer,
    PublicOrderTrackingSerializer,
)
from .services import compose_shipping_snapshot

_NON_DIGITS_RE = re.compile(r"\D+")
ORDER_NOT_FOUND_MESSAGE = "Order not found. Please check your Order ID and try again."


class RepeatPurchaseOrdersView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        from common.card_products import DIGITAL_CARD_TYPES, REVIEW_CARD_TYPE, recipient_card_type
        from nfc_cards.fulfilment import item_recipient_groups, valid_assignment
        from nfc_cards.review_groups import review_groups, saved_review_destination
        from .repeat_purchases import validate_repeat_source, repeat_contact

        result = {}

        def order_entry(order):
            if order.pk not in result:
                items = list(order.items.all())
                result[order.pk] = {
                    "id": order.pk, "order_number": order.order_number, "date": order.placed_at, "status": order.status,
                    "quantity": sum(item.qty for item in items),
                    "profile_quantity": sum(item.qty for item in items if item.card_type in DIGITAL_CARD_TYPES),
                    "review_quantity": sum(item.qty for item in items if item.card_type == REVIEW_CARD_TYPE),
                    "profiles": [], "review_groups": [],
                }
            return result[order.pk]

        digital_products = {}
        rows = OrderRecipient.objects.filter(order__customer=request.user, profile__isnull=False).exclude(
            card_type="REVIEW",
        ).select_related("order", "profile", "user").order_by("-order_id", "pk")
        for row in rows:
            if recipient_card_type(row) not in DIGITAL_CARD_TYPES:
                continue
            try:
                source = validate_repeat_source(row.pk, request.user.email, buyer_id=request.user.pk)
            except ValueError:
                continue
            group = order_entry(source.order)
            if any(p["profile_id"] == source.profile_id for p in group["profiles"]):
                continue
            if source.order_id not in digital_products:
                digital_products[source.order_id] = {row.pk: item for item, members, valid in item_recipient_groups(source.order)
                                                    if valid for row in members}
            product = digital_products[source.order_id].get(source.pk)
            if product is None:
                product = source.order.items.filter(card_type=recipient_card_type(source)).first()
            contact = repeat_contact(source)
            group["profiles"].append({"source_id": source.pk, "profile_id": source.profile_id,
                "full_name": source.name.strip() or source.user.full_name or "Profile recipient", "profile_name": contact["profile_name"],
                "configuration": source.profile_configuration,
                "purchase_configuration": "EXISTING" if source.repeat_source_id else source.profile_configuration,
                "product_id": product.product_id if product else "", "product_name": (product.name if product else "") or "Digital NFC Card",
                "existing_cards": source.user.nfc_cards.filter(card_type__in=("CUSTOM", "WOODEN")).count()})

        review_orders = Order.objects.filter(customer=request.user)
        groups = review_groups(order_ids=review_orders.values("pk"))
        assigned_counts, purchased_counts = {}, {}
        for group in groups:
            anchor = group["anchor"]
            assigned_counts[anchor.pk] = assigned_counts.get(anchor.pk, 0) + sum(
                valid_assignment(row, REVIEW_CARD_TYPE) for row in group["members"]
            )
            purchased_counts[anchor.pk] = purchased_counts.get(anchor.pk, 0) + len(group["members"])
        for group in groups:
            anchor, item = group["anchor"], group["item"]
            if not anchor.user.is_active or anchor.user.role != User.Role.CUSTOMER:
                continue
            targets = order_entry(group["order"])["review_groups"]
            if any(target["review_group_id"] == anchor.pk for target in targets):
                continue
            recipient_name = anchor.name.strip() or anchor.user.full_name or "Review recipient"
            business_name = anchor.review_business_name.strip()
            targets.append({
                "source_id": anchor.pk, "review_group_id": anchor.pk, "full_name": recipient_name,
                "profile_name": business_name or recipient_name, "business_name": business_name,
                "recipient_email": anchor.user.email, "destination": saved_review_destination(anchor.review_url),
                "original_order_number": anchor.order.order_number,
                "configuration": anchor.profile_configuration,
                "purchase_configuration": "EXISTING" if item.repeat_source_id else anchor.profile_configuration,
                "product_id": item.product_id, "product_name": item.name.strip() or "Google Review Card",
                "existing_cards": assigned_counts[anchor.pk], "purchased_cards": purchased_counts[anchor.pk],
            })

        paginator = StandardPagination()
        page = paginator.paginate_queryset(sorted(result.values(), key=lambda order: order["id"], reverse=True), request)
        return paginator.get_paginated_response(page)


class RepeatConsentInputSerializer(serializers.Serializer):
    source_id = serializers.IntegerField(min_value=1)
    approved = serializers.BooleanField()


class RepeatPurchaseConsentView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        from .models import RepeatPurchaseConsent
        from common.card_products import recipient_card_type
        rows = OrderRecipient.objects.filter(user=request.user, profile__user=request.user,
            order__payment_status="PAID").exclude(order__status="CANCELLED").exclude(order__customer=request.user).select_related("order__customer", "profile")
        result = {}
        for row in rows:
            if recipient_card_type(row) not in ("CUSTOM", "WOODEN"):
                continue
            key = (row.order_id, row.profile_id)
            result.setdefault(key, {"source_id": row.pk, "order_number": row.order.order_number,
                "purchaser_name": row.order.customer.full_name or "Purchaser",
                "approved": RepeatPurchaseConsent.objects.filter(source_order=row.order, profile=row.profile).exists()})
        return success(list(result.values()))

    @transaction.atomic
    def post(self, request):
        from .models import RepeatPurchaseConsent
        from common.card_products import recipient_card_type
        data = RepeatConsentInputSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        row = OrderRecipient.objects.select_for_update().filter(pk=data.validated_data["source_id"],
            user=request.user, profile__user=request.user).select_related("order", "profile").first()
        if row is None or recipient_card_type(row) not in ("CUSTOM", "WOODEN"):
            return error("This purchase authorization is unavailable.", status=404)
        from profiles.models import Profile
        Profile.objects.select_for_update().get(pk=row.profile_id)
        if data.validated_data["approved"]:
            if row.order.payment_status != "PAID" or row.order.status == "CANCELLED" or row.profile.status != "ACTIVE" or not Transaction.objects.filter(order=row.order, status="PAID").exists():
                return error("This purchase authorization is unavailable.", status=404)
            RepeatPurchaseConsent.objects.get_or_create(source_order=row.order, profile=row.profile)
        else:
            RepeatPurchaseConsent.objects.filter(source_order=row.order, profile=row.profile).delete()
        return success(message="Purchase authorization updated.")


class CustomerOrderListCreateView(APIView):
    """A customer's own orders — the counterpart to admin_api.orders, which
    lists/creates orders across all customers. This is the endpoint the
    public checkout flow posts to, and the one the customer's Orders page
    reads from, so both sides of an order agree with what admin sees."""

    permission_classes = [IsAuthenticated]

    def get(self, request):
        qs = (
            Order.objects.select_related("customer")
            .prefetch_related(
                "items",
                Prefetch("recipients", queryset=OrderRecipient.objects.select_related("user__onboarding", "profile", "assigned_card")),
            )
            .filter(customer=request.user)
        )
        paginator = StandardPagination()
        page = paginator.paginate_queryset(qs, request)
        return paginator.get_paginated_response(OrderSerializer(page, many=True).data)

    def post(self, request):
        serializer = CustomerOrderCreateSerializer(data=request.data, context={"request": request})
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        # Online payment proof belongs to payments.verify/webhook, never to
        # a client-controlled payment_method. This legacy route supports COD.
        if data["payment_method"] != Order.PaymentMethod.COD:
            return error("Start checkout and verify payment through the payments API.", errors={"code": "verified_payment_required"}, status=400)

        # Empty string (the serializer default) means "no key supplied" —
        # normalize to None so it lines up with the model's NULL-means-none
        # convention instead of colliding with other keyless orders under
        # the unique constraint.
        idempotency_key = data["idempotency_key"].strip() or None

        if idempotency_key is not None:
            existing = Order.objects.filter(customer=request.user, idempotency_key=idempotency_key).first()
            if existing is not None:
                # Same submission attempt replayed (double-click, retry) —
                # hand back the order that already exists instead of
                # creating a second one.
                return success(OrderSerializer(existing).data, message="Order placed.", status=200)

        # Re-verified at order time, never trusted from the address book or
        # the checkout page's own status — an address saved before PIN
        # verification existed, or a request sent straight to this API,
        # still can't order to a non-existent/mismatched PIN code.
        # Already validated to belong to request.user in
        # CustomerOrderCreateSerializer.validate_address_id.
        address = CustomerAddress.objects.get(pk=data["address_id"])
        try:
            address_errors = pincode_service.verify_saved_address(address).errors
        except pincode_service.PincodeServiceUnavailable:
            return error(pincode_service.UNAVAILABLE_MESSAGE, status=503)
        if address_errors:
            return error(
                "Your delivery address could not be verified. Please update the PIN code or address and try again.",
                errors={"address_id": list(address_errors.values()), **address_errors},
                status=400,
            )

        # Normal checkout uses the purchaser's cart; additional cards use a
        # separately authorized, catalog-priced selection without cart writes.
        if "existing_profile_purchase" in data:
            from .repeat_checkout import selected_repeat_cart
            cart = selected_repeat_cart(request.user, data["existing_profile_purchase"])
        else:
            cart = get_or_create_cart(request.user)
        cart_items = list(cart.items.all())
        if not cart_items:
            return error("Your cart is empty.", status=400)

        # Real, backend-computed pricing per line — never the price a
        # client claims (see orders.pricing.price_lines).
        try:
            priced_items, amount = price_lines(
                cart_items,
                customer=request.user,
                promo_code=cart.promo_code or None,
                selected_offer_id=cart.applied_offer_id,
            )
        except ProductUnavailable as exc:
            return error(
                f"{exc.name} is no longer available. Please remove it from your cart to continue.",
                status=400,
            )

        # Checkout currently offers free shipping. Keep that policy owned by
        # the server, consistent with payments.create_checkout_session; the
        # legacy client field must never reduce the computed order total.
        shipping = Decimal("0.00")
        if not address.phone.strip():
            return error("A delivery phone number is required.", errors={"address_id": ["Add a delivery phone number."]}, status=400)
        shipping_snapshot = compose_shipping_snapshot(address)
        try:
            purchaser_contact = validate_purchaser_contact(data.get("purchaser_contact"), default_name=request.user.full_name, default_phone=request.user.phone)
        except CheckoutError as exc:
            return error(exc.message, errors=exc.errors, status=exc.status)

        try:
            with transaction.atomic():
                from orders.models import lock_sqlite_order_writes
                lock_sqlite_order_writes()
                # Locks this customer's own row for the rest of the
                # transaction, so two near-simultaneous checkout attempts
                # from the same customer (two tabs, a double-click that
                # slips past the idempotency-key check) can't both read
                # "no paid order yet" and both consume the first-order
                # discount — the second one blocks here until the first
                # commits, by which point its own order already exists and
                # is_first_order_eligible sees it. (On this project's
                # current SQLite backend, SQLite's own single-writer lock
                # already serializes this; select_for_update makes the same
                # guarantee explicit and forward-compatible with Postgres.)
                User.objects.select_for_update().get(pk=request.user.pk)
                # Recheck after serialization: a competing request may have
                # committed while this request waited for the checkout lock.
                if idempotency_key is not None:
                    existing = Order.objects.filter(customer=request.user, idempotency_key=idempotency_key).first()
                    if existing is not None:
                        return success(OrderSerializer(existing).data, message="Order placed.", status=200)
                recipient_details = validate_recipients(
                    data.get("recipients"),
                    sum(item.qty for item in cart_items),
                    request.user.email,
                    product_slots=checkout_product_slots(cart_items),
                )
                recipient_allocations = [None] * len(recipient_details)
                for index, recipient in recipient_claim_order(recipient_details):
                    recipient_allocations[index] = claim_recipient_email(
                        recipient["email"], request.user.email, index=index,
                        card_type=recipient["card_type"], profile_configuration=recipient.get("profile_configuration", "INDIVIDUAL"), repeat_source_id=recipient.get("repeat_source_id"),
                    )
                first_order = calculate_first_order_discount(amount, request.user)
                final_amount = first_order["final_amount"]

                order = Order.objects.create(
                    customer=request.user,
                    purchaser_name=purchaser_contact["full_name"],
                    purchaser_email=request.user.email,
                    purchaser_phone=purchaser_contact["phone"],
                    delivery_phone=address.phone,
                    idempotency_key=idempotency_key,
                    amount=final_amount,
                    first_order_discount_percentage=first_order["percentage"],
                    first_order_discount_amount=first_order["discount_amount"] if first_order["is_first_order"] else None,
                    shipping=shipping,
                    payment_method=data["payment_method"],
                    payment_status=Order.PaymentStatus.PENDING,
                    **shipping_snapshot,
                )
                OrderItem.objects.bulk_create(
                    [
                        OrderItem(
                            order=order,
                            product_id=p["item"].product_id,
                            name=p["item"].name,
                            card_type=p["item"].card_type,
                            color=p["item"].color_name,
                            qty=p["item"].qty,
                            repeat_source_id=getattr(p["item"], "repeat_source_id", None),
                            profile_configuration=getattr(p["item"], "profile_configuration", "INDIVIDUAL"),
                            pricing_tier=p["pricing_tier"],
                            price=p["unit_price"],
                            original_price=p["original_price"],
                            discount_type=p["discount_type"],
                            discount_value=p["discount_value"],
                            discount_amount=p["discount_amount"],
                            promo_code_used=p["promo_code_used"],
                            applied_offer=p["applied_offer"],
                        )
                        for p in priced_items
                    ]
                )
                Transaction.objects.create(
                    order=order,
                    amount=final_amount + shipping,
                    method=data["payment_method"],
                    status=Order.PaymentStatus.PENDING,
                )
                # Keep the recipient snapshots and buyer-owned email holds;
                # accounts and profiles are linked after payment is recorded.
                recipient_rows = OrderRecipient.objects.bulk_create([
                    OrderRecipient(
                        order=order, name=r["full_name"], email=r["email"],
                        phone=r["phone"], card_type=r["card_type"], profile_configuration=r.get("profile_configuration", "INDIVIDUAL"), repeat_source_id=r.get("repeat_source_id"), shared_group=r.get("shared_group", ""),
                        email_allocation=allocation,
                    )
                    for r, allocation in zip(recipient_details, recipient_allocations)
                    for _ in range(r.get("quantity", 1))
                ])

        except CheckoutError as exc:
            return error(exc.message, errors=exc.errors, status=exc.status)
        except IntegrityError:
            # Lost a race against another request carrying the exact same
            # key (two near-simultaneous submissions of the same attempt) —
            # the database's unique constraint is the actual guard here;
            # this just returns whichever order won instead of erroring.
            if idempotency_key is None:
                raise
            existing = Order.objects.filter(customer=request.user, idempotency_key=idempotency_key).first()
            if existing is None:
                raise
            return success(OrderSerializer(existing).data, message="Order placed.", status=200)

        # Only this customer's cart — clear_cart is scoped by
        # cart__customer=request.user, never a global clear.
        if "existing_profile_purchase" not in data:
            clear_cart(request.user)
        order.refresh_from_db()
        return success(OrderSerializer(order).data, message="Order placed.", status=201)


class CustomerOrderDetailView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        order = (
            Order.objects.select_related("customer")
            .prefetch_related(
                "items",
                Prefetch("recipients", queryset=OrderRecipient.objects.select_related("user__onboarding", "profile", "assigned_card")),
            )
            .filter(pk=pk, customer=request.user)
            .first()
        )
        if order is None:
            return error("Order not found.", status=404)
        return success(OrderSerializer(order).data)


CUSTOMER_CANCELLABLE_STATUSES = {Order.Status.PENDING, Order.Status.PROCESSING}
CANCEL_REJECTION_MESSAGES = {
    Order.Status.SHIPPED: "Unable to cancel this order because it has been shipped.",
    Order.Status.OUT_FOR_DELIVERY: "Unable to cancel this order because it has been shipped.",
    Order.Status.DELIVERED: "Unable to cancel this order because it has been delivered.",
    Order.Status.COMPLETED: "Unable to cancel this order because it has been delivered.",
    Order.Status.CANCELLED: "This order has already been cancelled.",
}


class CustomerOrderCancelView(APIView):
    """Allow customers to cancel their own unpaid orders before shipment."""

    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        with transaction.atomic():
            order = Order.objects.select_for_update().filter(pk=pk, customer=request.user).first()
            if order is None:
                return error("Order not found.", status=404)
            if order.status not in CUSTOMER_CANCELLABLE_STATUSES:
                return error(
                    CANCEL_REJECTION_MESSAGES.get(order.status, "This order can no longer be cancelled."),
                    status=400,
                )
            if order.payment_status in (Order.PaymentStatus.PAID, Order.PaymentStatus.REFUNDED):
                return error("Customers cannot cancel an order after successful payment.", status=403)
            apply_status_transition(order, Order.Status.CANCELLED)

        order = Order.objects.select_related("customer").prefetch_related("items").get(pk=order.pk)
        return success(OrderSerializer(order).data, message="Order cancelled.")


class OrderTrackingIPThrottle(SimpleRateThrottle):
    """One shared per-IP lookup budget, including signed-in callers."""

    scope = "order_tracking"

    def get_cache_key(self, request, view):
        return self.cache_format % {"scope": self.scope, "ident": self.get_ident(request)}


class PublicOrderTrackingView(APIView):
    """Unauthenticated order lookup for the public /track-order marketing
    page — a visitor who has (or was given) the order's public
    order_number (e.g. "NXTRK483920", not the internal numeric id) can
    check its shipment status without signing in, the same way a
    courier's own public tracking page works. Returns
    PublicOrderTrackingSerializer's deliberately narrower field set,
    never the full customer/admin shape."""

    permission_classes = [AllowAny]
    throttle_classes = [OrderTrackingIPThrottle]

    def get(self, request, order_number):
        # Case-insensitive: "nxtrk483920" and "NXTRK483920" must resolve to
        # the same order — order_number is always stored upper-case (see
        # Order.generate_order_number), but a visitor may type/paste it in
        # any case.
        order = (
            Order.objects.select_related("customer")
            .prefetch_related("items")
            .filter(order_number__iexact=order_number.strip())
            .first()
        )
        if order is None:
            return error("Order not found.", status=404)
        # Predictable identifiers must never grant access to order information.
        owner = request.user.is_authenticated and (
            request.user.pk == order.customer_id or request.user.is_staff
        )
        token = request.query_params.get("token", "")
        if not owner and token != str(order.tracking_token):
            return error("Order not found.", status=404)
        return success(PublicOrderTrackingSerializer(order).data)


class OrderTrackingByTokenView(APIView):
    """Public Track Order lookup — no authentication, reads the exact same
    Order table admin_api.orders and the customer's own Orders page use
    (see OrderTrackingByTokenSerializer for what's deliberately excluded).
    Accepts either a bare numeric id ("13") or the "ORD000013"-formatted
    identifier shown on the payment-success page — both resolve to the same
    real row; this is not a second tracking system.

    SECURITY: the order id alone is NOT treated as a secret — it's just the
    row's sequential pk, trivially guessable/incrementable. A request must
    also present the matching `Order.tracking_token` (an opaque UUID handed
    to the customer once, on their own order's detail response, and baked
    into the "Track Your Order" link on the payment-success page) — without
    it, or with a token that doesn't belong to that exact order, this
    returns the same 404 as an order that doesn't exist, so a caller can't
    even confirm the order id itself is valid. A logged-in customer viewing
    their *own* orders never uses this endpoint at all — that's
    CustomerOrderDetailView, scoped by `customer=request.user`."""

    permission_classes = [AllowAny]
    throttle_classes = [OrderTrackingIPThrottle]

    def get(self, request):
        raw = request.query_params.get("order", "").strip()
        digits = _NON_DIGITS_RE.sub("", raw)
        token = request.query_params.get("token", "").strip()
        if not digits or not token:
            return error(ORDER_NOT_FOUND_MESSAGE, status=404)

        try:
            if raw.upper().startswith(("VRG-", "NXTRK")):
                order = Order.objects.filter(order_number__iexact=raw, tracking_token=token).first()
            else:
                order = Order.objects.filter(pk=int(digits), tracking_token=token).first()
        except (ValueError, ValidationError):
            # Malformed UUID in `token` — same "not found" response as any
            # other invalid credential, so this never distinguishes "bad
            # token format" from "no such order" for an attacker.
            return error(ORDER_NOT_FOUND_MESSAGE, status=404)

        if order is None:
            return error(ORDER_NOT_FOUND_MESSAGE, status=404)

        return success(OrderTrackingByTokenSerializer(order).data)
