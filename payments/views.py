import json
import logging
from collections.abc import Mapping

from rest_framework import serializers
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.throttling import AnonRateThrottle, UserRateThrottle
from rest_framework.views import APIView

from accounts.models import User
from accounts.onboarding import purchaser_setup_state
from common.response import error, success
from common.card_products import CARD_TYPES, DIGITAL_CARD_TYPE

from . import razorpay, sms, verification
from .models import CheckoutSession, CheckoutVerification
from .reservations import checkout_token, owned_checkout
from .services import (
    CheckoutError,
    cancel_checkout_session,
    confirm_dummy_payment,
    create_checkout_session,
    dummy_payments_enabled,
    fulfill_checkout,
    is_recipient_email_available,
    mark_failed,
    normalize_recipient_email,
    RECIPIENT_EMAIL_ALLOCATED_MESSAGE,
    RECIPIENT_EMAIL_AVAILABLE_MESSAGE,
    RECIPIENT_EMAIL_INVALID_MESSAGE,
)

logger = logging.getLogger("payments")


class CheckoutAnonThrottle(AnonRateThrottle):
    scope = "checkout"


class CheckoutUserThrottle(UserRateThrottle):
    scope = "checkout"


class RecipientEmailAvailabilityThrottle(AnonRateThrottle):
    """One per-IP budget for this public, unauthenticated lookup endpoint."""

    scope = "recipient_email_availability"


def _activated_customer(request):
    user = request.user
    if user and user.is_authenticated and user.role == User.Role.CUSTOMER:
        return user
    return None


def _verified_purchaser_auth(request, session):
    """Payment references alone must never become login credentials.

    Reuse the checkout's email OTP proof, bound to its browser session ref.
    This helper is called only after signature/amount/payment validation.
    Webhooks never issue browser sessions.
    """
    if (
        not session.email_verified or not session.order.customer.is_active
        or session.email.strip().lower() != session.order.customer.email.strip().lower()
    ):
        return None
    if session.order.customer.role != User.Role.CUSTOMER:
        return None
    proof = request.data.get("email_verification_token")
    session_ref = request.data.get("session_ref", "")
    if not isinstance(proof, str) or not isinstance(session_ref, str):
        return None
    if not verification.check_token(CheckoutVerification.Channel.EMAIL, session.email, proof, session_ref):
        return None
    from accounts.views import _auth_payload
    return _auth_payload(session.order.customer, purchaser_checkout=session)


class GuestContactSerializer(serializers.Serializer):
    full_name = serializers.CharField(max_length=150)
    email = serializers.EmailField()
    phone = serializers.RegexField(r"^[6-9]\d{9}$", error_messages={"invalid": "Enter a valid 10-digit mobile number."})


class GuestAddressSerializer(serializers.Serializer):
    phone = serializers.RegexField(r"^\+?[0-9 ().-]{7,20}$", max_length=20, required=False)
    address_line1 = serializers.CharField(max_length=255)
    address_line2 = serializers.CharField(max_length=255, required=False, allow_blank=True, default="")
    landmark = serializers.CharField(max_length=100, required=False, allow_blank=True, default="")
    locality = serializers.CharField(max_length=100, required=False, allow_blank=True, default="")
    city = serializers.CharField(max_length=100)
    district = serializers.CharField(max_length=100)
    state = serializers.CharField(max_length=100)
    pincode = serializers.RegexField(r"^[1-9]\d{5}$", error_messages={"invalid": "Enter a valid 6-digit PIN code."})
    country = serializers.CharField(max_length=100, required=False, default="India")
    latitude = serializers.FloatField(required=False, allow_null=True, min_value=-90, max_value=90)
    longitude = serializers.FloatField(required=False, allow_null=True, min_value=-180, max_value=180)


class RazorpayConfigView(APIView):
    """Whether online payment is available, and the public key id the
    browser needs to open Razorpay Checkout. Never returns any secret."""

    permission_classes = [AllowAny]
    authentication_classes = []

    def get(self, request):
        enabled = razorpay.is_configured()
        return success(
            {
                "enabled": enabled,
                "key_id": razorpay.public_key_id() if enabled else "",
                "currency": "INR",
                "sms_otp_enabled": sms.is_configured(),
                # Temporary test payments (never on the live site by default).
                "dummy_enabled": dummy_payments_enabled(),
            }
        )


class RecipientEmailAvailabilitySerializer(serializers.Serializer):
    checkout_id = serializers.UUIDField(required=False)
    checkout_token = serializers.CharField(required=False)
    profile_configuration = serializers.ChoiceField(choices=["INDIVIDUAL", "SHARED"], default="INDIVIDUAL")
    card_type = serializers.ChoiceField(choices=CARD_TYPES, required=False, default=DIGITAL_CARD_TYPE)
    email = serializers.EmailField(
        max_length=254,
        error_messages={"invalid": RECIPIENT_EMAIL_INVALID_MESSAGE},
    )
    buyer_email = serializers.EmailField(max_length=254, required=False, allow_blank=True)

    def validate_email(self, value):
        return normalize_recipient_email(value)

    def validate_buyer_email(self, value):
        return normalize_recipient_email(value)


class RecipientEmailAvailabilityView(APIView):
    """Checks NFC allocation eligibility without revealing account details."""

    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_classes = [RecipientEmailAvailabilityThrottle]

    def post(self, request):
        serializer = RecipientEmailAvailabilitySerializer(data=request.data)
        if not serializer.is_valid():
            return error(
                RECIPIENT_EMAIL_INVALID_MESSAGE,
                errors={"email": [RECIPIENT_EMAIL_INVALID_MESSAGE]},
                status=400,
            )
        customer = _activated_customer(request)
        buyer_email = (
            customer.email
            if customer is not None
            else serializer.validated_data.get("buyer_email", "")
        )
        checkout_id = serializer.validated_data.get("checkout_id")
        if checkout_id:
            try:
                owned = owned_checkout(checkout_id, serializer.validated_data.get("checkout_token"))
                if normalize_recipient_email(buyer_email) != normalize_recipient_email(owned.email):
                    raise CheckoutError("This checkout belongs to another purchaser.", status=403)
            except CheckoutError as exc:
                return error(exc.message, status=exc.status)
        available = is_recipient_email_available(
            serializer.validated_data["email"], buyer_email,
            checkout_session_id=checkout_id,
            card_type=serializer.validated_data["card_type"], profile_configuration=serializer.validated_data["profile_configuration"],
        )
        from orders.models import RecipientEmailAllocation
        from .services import (
            _live_recipient_reservations, _allocation_has_recipient_order,
            _recipient_email_has_assigned_card, _recipient_email_is_admin,
        )
        from common.card_products import REVIEW_CARD_TYPE, allocation_card_type
        from django.db.models import Q
        email = serializer.validated_data["email"]
        card_type = serializer.validated_data["card_type"]
        reserved = False
        if not available:
            claims = list(RecipientEmailAllocation.objects.filter(normalized_email=email).filter(
                Q(card_type=allocation_card_type(card_type)) | Q(card_type="")))
            if card_type == REVIEW_CARD_TYPE:
                eligible = not _recipient_email_is_admin(email)
            else:
                eligible = not _recipient_email_has_assigned_card(email, card_type=card_type) and not any(
                    _allocation_has_recipient_order(claim) for claim in claims)
            reserved = eligible and any(_live_recipient_reservations(claim).exists() for claim in claims)
        return success({
            "available": available,
            "reason": "available" if available else "reserved" if reserved else "allocated",
            "message": (
                RECIPIENT_EMAIL_AVAILABLE_MESSAGE if available
                else "This email is temporarily reserved by another checkout. Please try again later." if reserved
                else "Please use a customer email address for this Review card." if card_type == REVIEW_CARD_TYPE
                else RECIPIENT_EMAIL_ALLOCATED_MESSAGE
            ),
        })


class CheckoutCancelSerializer(serializers.Serializer):
    checkout_id = serializers.UUIDField()
    checkout_token = serializers.CharField(required=False)


class CheckoutCancelView(APIView):
    """Releases a checkout's recipient holds when the buyer closes payment."""

    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_classes = [CheckoutAnonThrottle, CheckoutUserThrottle]

    def post(self, request):
        serializer = CheckoutCancelSerializer(data=request.data)
        if not serializer.is_valid():
            return error("This checkout wasn't found. Please start again.", status=404)
        try:
            owned_checkout(serializer.validated_data["checkout_id"], serializer.validated_data.get("checkout_token"))
            result = cancel_checkout_session(serializer.validated_data["checkout_id"])
        except CheckoutError as exc:
            return error(exc.message, errors=exc.errors, status=exc.status)
        return success(result, message="Checkout closed." if result["released"] else "Payment is complete or awaiting reconciliation.")


class ExistingProfileQuoteView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        from orders.repeat_checkout import selected_repeat_cart
        from customer_management.customer_cart.serializers import CartSerializer
        from customer_management.customer_cart.services import available_offers
        customer = _activated_customer(request)
        if customer is None:
            return error("Please sign in as a purchaser.", status=403)
        cart = selected_repeat_cart(customer, request.data)
        return success({"cart": CartSerializer(cart, context={"customer": customer}).data,
                        "offers": available_offers(customer, cart),
                        **({"replacement": cart.replacement_target.details()} if cart.replacement_target else {})})


class RazorpayCheckoutView(APIView):
    """Starts a Razorpay payment. A signed-in customer pays for their own
    cart with one of their saved addresses; a guest sends contact details,
    a delivery address and their cart lines (product ids + quantities only —
    prices always come from the catalogue)."""

    permission_classes = [AllowAny]
    throttle_classes = [CheckoutAnonThrottle, CheckoutUserThrottle]

    def post(self, request):
        if not isinstance(request.data, Mapping):
            return error("Please check your details.", errors={"non_field_errors": ["Expected an object."]})
        if "existing_profile_purchase" in request.data and not isinstance(request.data["existing_profile_purchase"], Mapping):
            return error("Please select an authorized existing profile.", errors={"existing_profile_purchase": ["Expected a selection object."]})
        customer = _activated_customer(request)
        # "dummy" = temporary test payment instead of Razorpay (refused unless
        # DUMMY_PAYMENTS_ENABLED); anything else is Razorpay.
        provider = (
            CheckoutSession.Provider.DUMMY
            if str(request.data.get("provider", "")).lower() == "dummy"
            else CheckoutSession.Provider.RAZORPAY
        )
        try:
            if customer is not None:
                session = create_checkout_session(
                    customer=customer,
                    purchaser_contact=request.data.get("purchaser_contact"),
                    address_id=request.data.get("address_id"),
                    recipients=request.data.get("recipients"),
                    provider=provider,
                    defer_reservation=request.data.get("preview") is True,
                    existing_profile_purchase=request.data.get("existing_profile_purchase"),
                )
            else:
                if "existing_profile_purchase" in request.data:
                    return error("Sign in to check out with an existing card.", status=403)
                contact = GuestContactSerializer(data=request.data.get("contact") or {})
                address = GuestAddressSerializer(data=request.data.get("address") or {})
                contact_ok, address_ok = contact.is_valid(), address.is_valid()
                if not (contact_ok and address_ok):
                    return error(
                        "Please check your details.",
                        errors={"contact": contact.errors if not contact_ok else {}, "address": address.errors if not address_ok else {}},
                    )
                session = create_checkout_session(
                    contact=contact.validated_data,
                    address=address.validated_data,
                    items=request.data.get("items"),
                    recipients=request.data.get("recipients"),
                    email_token=request.data.get("email_verification_token"),
                    phone_token=request.data.get("phone_verification_token"),
                    session_ref=request.data.get("session_ref", ""),
                    provider=provider,
                    defer_reservation=request.data.get("preview") is True,
                )
        except CheckoutError as exc:
            return error(exc.message, errors=exc.errors, status=exc.status)

        return success(
            {
                "checkout_id": str(session.public_id),
                "checkout_token": checkout_token(session),
                "razorpay_order_id": session.razorpay_order_id,
                "key_id": razorpay.public_key_id(),
                "amount": session.amount_paise,
                "currency": session.currency,
                "summary": {
                    "subtotal": str(session.subtotal),
                    "first_order_discount_amount": str(session.first_order_discount_amount or 0),
                    "shipping": str(session.shipping),
                    "total": str(session.total),
                },
                "prefill": {"name": session.full_name, "email": session.email, "contact": session.phone},
                "provider": session.provider,
                # Server-priced lines, for the payment confirmation screen.
                "lines": [
                    {"name": line["name"], "qty": line["qty"], "unit_price": line["unit_price"], "pricing_tier": line["pricing_tier"]}
                    for line in session.lines
                ],
            },
            status=201,
        )


class OtpThrottle(AnonRateThrottle):
    scope = "checkout_otp"


def _channel(request):
    if not isinstance(request.data, Mapping):
        return None
    value = str(request.data.get("channel", "")).upper()
    return value if value in CheckoutVerification.Channel.values else None


class CheckoutOtpSendView(APIView):
    """Sends a 6-digit code to a guest's email or mobile number before
    checkout. Rate-limited per IP, with a per-destination cooldown."""

    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_classes = [OtpThrottle]

    def post(self, request):
        channel = _channel(request)
        if channel is None:
            return error("Choose email or mobile verification.", errors={"channel": ["Invalid."]})
        try:
            cooldown = verification.send_code(
                channel, request.data.get("destination"), request.data.get("session_ref", "")
            )
        except verification.VerificationError as exc:
            errors = {"code": exc.code}
            if exc.retry_after:
                errors["retry_after"] = exc.retry_after
            return error(exc.message, errors=errors, status=exc.status)
        return success({"resend_after": cooldown}, message="Verification code sent.")


class CheckoutOtpVerifyView(APIView):
    """Checks a code; a correct one returns the verification token the
    checkout endpoint requires."""

    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_classes = [OtpThrottle]

    def post(self, request):
        channel = _channel(request)
        if channel is None:
            return error("Choose email or mobile verification.", errors={"channel": ["Invalid."]})
        try:
            token = verification.verify_code(
                channel,
                request.data.get("destination"),
                request.data.get("code"),
                request.data.get("session_ref", ""),
            )
        except verification.VerificationError as exc:
            return error(exc.message, errors={"code": exc.code}, status=exc.status)
        return success({"verification_token": token}, message="Verified.")


class RazorpayVerifyView(APIView):
    """Called by the browser after Razorpay Checkout reports success. The
    payment is trusted only if Razorpay's signature checks out against our
    key secret — never because the browser says so."""

    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_classes = [CheckoutAnonThrottle]

    def post(self, request):
        if not isinstance(request.data, Mapping):
            return error("We couldn't verify this payment.", errors={"code": "invalid_signature"}, status=400)
        order_id = str(request.data.get("razorpay_order_id", ""))
        payment_id = str(request.data.get("razorpay_payment_id", ""))
        signature = str(request.data.get("razorpay_signature", ""))
        if not (order_id and payment_id and razorpay.verify_payment_signature(order_id, payment_id, signature)):
            logger.warning("payments.verify.bad_signature")
            return error("We couldn't verify this payment.", errors={"code": "invalid_signature"}, status=400)
        try:
            session, account_created = fulfill_checkout(order_id, payment_id, via="verify")
        except CheckoutError as exc:
            return error(exc.message, errors=exc.errors, status=exc.status)
        order = session.order
        return success(
            {
                "order_id": order.pk,
                "order_number": order.order_number,
                "tracking_token": str(order.tracking_token),
                "email": session.email,
                # True while the account is waiting for its first password
                # setup — the page then points the buyer to their inbox.
                "account_created": account_created or order.customer.must_change_password,
                "purchaser_setup": purchaser_setup_state(order),
                "purchaser_auth": _verified_purchaser_auth(request, session),
                "payment_method": order.payment_method,
            },
            message="Payment verified. Your order is confirmed.",
        )


class DummyPaymentConfirmView(APIView):
    """POST {checkout_id, amount} — completes a temporary test payment for a
    checkout started with provider "dummy". Refused unless
    DUMMY_PAYMENTS_ENABLED. Idempotent: confirming again returns the same
    order. `amount` (paise) must match the server-priced total."""

    permission_classes = [AllowAny]
    throttle_classes = [CheckoutAnonThrottle, CheckoutUserThrottle]

    def post(self, request):
        if not isinstance(request.data, Mapping):
            return error("Invalid payload.", status=400)
        checkout_id = str(request.data.get("checkout_id", ""))
        amount = request.data.get("amount")
        try:
            amount_paise = int(amount) if amount is not None else None
        except (TypeError, ValueError, OverflowError):
            return error("Invalid amount.", status=400)
        try:
            session, account_created = confirm_dummy_payment(checkout_id, amount_paise=amount_paise)
        except CheckoutError as exc:
            return error(exc.message, errors=exc.errors, status=exc.status)
        order = session.order
        return success(
            {
                "order_id": order.pk,
                "order_number": order.order_number,
                "tracking_token": str(order.tracking_token),
                "email": session.email,
                "account_created": account_created or order.customer.must_change_password,
                "payment_method": order.payment_method,
                "purchaser_setup": purchaser_setup_state(order),
                "purchaser_auth": _verified_purchaser_auth(request, session),
            },
            message="Test payment completed. Your order is confirmed.",
        )


class RazorpayWebhookView(APIView):
    """Razorpay → us. Authenticated by the X-Razorpay-Signature HMAC over
    the raw body (RAZORPAY_WEBHOOK_SECRET). Fulfilment is idempotent, so
    Razorpay's retries and a webhook racing the browser's verify call both
    end in exactly one order and one account."""

    permission_classes = [AllowAny]
    authentication_classes = []

    def post(self, request):
        raw = request.body
        if not razorpay.verify_webhook_signature(raw, request.headers.get("X-Razorpay-Signature", "")):
            return error("Invalid signature.", status=400)
        try:
            event = json.loads(raw.decode() or "{}")
        except ValueError:
            return error("Invalid payload.", status=400)

        if not isinstance(event, Mapping):
            return error("Invalid payload.", status=400)
        payload = event.get("payload") or {}
        if not isinstance(payload, Mapping):
            return error("Invalid payload.", status=400)
        payment_data, order_data = payload.get("payment") or {}, payload.get("order") or {}
        if not isinstance(payment_data, Mapping) or not isinstance(order_data, Mapping):
            return error("Invalid payload.", status=400)
        payment, order = payment_data.get("entity") or {}, order_data.get("entity") or {}
        if not isinstance(payment, Mapping) or not isinstance(order, Mapping):
            return error("Invalid payload.", status=400)
        name = event.get("event", "")
        order_id = payment.get("order_id") or order.get("id")
        if not order_id:
            return success(message="Ignored.")

        if name in ("payment.captured", "order.paid"):
            session = CheckoutSession.objects.filter(razorpay_order_id=order_id).first()
            if session is None:
                return success(message="Ignored.")
            try:
                amount = int(payment["amount"]) if payment.get("amount") is not None else None
            except (TypeError, ValueError, OverflowError):
                return error("Invalid payload.", status=400)
            if amount is not None and amount != session.amount_paise:
                logger.error("payments.webhook.amount_mismatch order=%s", order_id)
                return success(message="Amount mismatch — not fulfilled.")
            try:
                fulfill_checkout(order_id, payment.get("id") or session.razorpay_payment_id or "", via="webhook")
            except CheckoutError as exc:
                logger.warning(
                    "payments.webhook.fulfillment_rejected order=%s reason=%s",
                    order_id,
                    exc.message,
                )
                return success(message="Ignored.")
            return success(message="Fulfilled.")
        if name == "payment.failed":
            mark_failed(order_id)
            return success(message="Recorded.")
        return success(message="Ignored.")
