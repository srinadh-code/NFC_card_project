import logging
import re
import time
import uuid
from datetime import timedelta
from decimal import Decimal
from functools import wraps
from types import SimpleNamespace

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import IntegrityError, OperationalError, connection, transaction
from django.db.models import Q
from django.db.models.functions import Lower, Trim
from django.utils import timezone
from rest_framework import serializers

from accounts import onboarding
from accounts.models import CustomerOnboarding, User
from common.discounts import calculate_first_order_discount, get_catalog_product
from common.card_products import (
    CARD_TYPES, DIGITAL_CARD_TYPES, DIGITAL_CARD_TYPE, REVIEW_CARD_TYPE,
    allocation_card_type, recipient_card_type, recipient_product_slots,
)
from customer_management.customer_addresses import pincode as pincode_service
from customer_management.customer_addresses.models import CustomerAddress
from customer_management.customer_cart.services import clear_cart, get_or_create_cart
from orders.models import (
    Order,
    OrderItem,
    OrderRecipient,
    RecipientEmailAllocation,
    RecipientEmailReservation,
    Transaction,
)
from orders.pricing import ProductUnavailable, price_lines
from orders.services import compose_shipping_snapshot, create_order_recipients

from . import razorpay, verification
from .models import CheckoutSession, CheckoutVerification

logger = logging.getLogger("payments")

MAX_LINE_QUANTITY = 10
RECIPIENT_EMAIL_AVAILABLE_MESSAGE = "Email available for NFC card allocation."
RECIPIENT_EMAIL_ALLOCATED_MESSAGE = "This email is already assigned to another NFC card. Please enter a different email."
RECIPIENT_EMAIL_INVALID_MESSAGE = "Please enter a valid email address."
RECIPIENT_PHONE_INVALID_MESSAGE = "Enter a valid Indian mobile number with or without +91."
# Recipient mobile: 9876543210, 919876543210 or +919876543210, where the
# 10-digit number starts with 6-9. ASCII digits only ([0-9], not \d, which
# also matches non-ASCII digits). Mirrors INDIAN_MOBILE_RE in
# frontend/src/lib/checkout-recipients.ts — keep the two in sync.
RECIPIENT_MOBILE_RE = re.compile(r"(?:\+91|91)?([6-9][0-9]{9})")


def normalize_recipient_mobile(value):
    """Return the bare 10-digit mobile number for an accepted recipient
    phone (optional +91/91 prefix removed), or None when it is invalid."""
    if not isinstance(value, str):
        return None
    match = RECIPIENT_MOBILE_RE.fullmatch(value.strip())
    return match.group(1) if match else None


ADDRESS_FIELDS = (
    "address_line1",
    "address_line2",
    "landmark",
    "locality",
    "city",
    "district",
    "state",
    "pincode",
    "country",
)


class CheckoutError(Exception):
    """A checkout request that can't proceed — message is safe to show."""

    def __init__(self, message, *, errors=None, status=400):
        super().__init__(message)
        self.message = message
        self.errors = errors or {}
        self.status = status


def guest_lines(items):
    """Turns a guest's [{product_id, qty}] into priceable lines using only
    the catalogue — names, card types and prices never come from the client."""
    if not isinstance(items, list) or not items:
        raise CheckoutError("Your cart is empty.")
    lines = []
    for raw in items:
        if not isinstance(raw, dict):
            raise CheckoutError("Each cart item must be an object.")
        if raw.get("repeat_source_id"):
            raise CheckoutError("Existing-profile purchases require authenticated checkout.")
        product_id = str(raw.get("product_id", "")).strip()
        raw_qty = raw.get("qty", 0)
        qty = raw_qty if type(raw_qty) is int else 0
        if isinstance(raw_qty, str) and re.fullmatch(r"[0-9]+", raw_qty):
            # Bound conversion before int(): Python rejects overlong digit
            # strings. Leading zeroes do not change a legitimate quantity.
            digits = raw_qty.lstrip("0")
            if 0 < len(digits) <= len(str(MAX_LINE_QUANTITY)):
                qty = int(digits)
        if qty < 1 or qty > MAX_LINE_QUANTITY:
            raise CheckoutError(f"Quantity must be between 1 and {MAX_LINE_QUANTITY}.")
        product = get_catalog_product(None, product_id) if product_id else None
        if product is None:
            raise CheckoutError("One of the products in your cart is no longer available. Please update your cart.")
        lines.append(
            SimpleNamespace(
                profile_configuration=raw.get("profile_configuration", "INDIVIDUAL"),
                product_id=product_id.upper(),
                name=product.name,
                card_type=product.card_type,
                color_name=product.color_name,
                qty=qty,
                price=product.price,
            )
        )
    return lines


def serialize_priced_lines(priced_items):
    def money(value):
        return None if value is None else str(value)

    return [
        {
            "product_id": p["item"].product_id,
            "name": p["item"].name,
            "card_type": p["item"].card_type,
            "color": p["item"].color_name,
            "repeat_source_id": getattr(p["item"], "repeat_source_id", None),
            **({"purchase_flow": "existing_profile"} if getattr(p["item"], "existing_profile_purchase", False) else {}),
            "qty": p["item"].qty,
            "profile_configuration": getattr(p["item"], "profile_configuration", "INDIVIDUAL"),
            "unit_price": money(p["unit_price"]),
            "original_price": money(p["original_price"]),
            "discount_type": p["discount_type"],
            "discount_value": money(p["discount_value"]),
            "discount_amount": money(p["discount_amount"]),
            "promo_code_used": p["promo_code_used"],
            "applied_offer_id": p["applied_offer"].pk if p["applied_offer"] else None,
            "pricing_tier": p["pricing_tier"],
        }
        for p in priced_items
    ]


def _verify_address(address):
    try:
        result = pincode_service.verify_address(
            address_line1=address.address_line1,
            address_line2=address.address_line2,
            landmark=address.landmark,
            country=address.country,
            locality=address.locality,
            city=address.city,
            district=address.district,
            state=address.state,
            pincode=address.pincode,
        )
    except pincode_service.PincodeServiceUnavailable:
        raise CheckoutError(pincode_service.UNAVAILABLE_MESSAGE, status=503)
    if result.errors:
        raise CheckoutError(
            "Your delivery address could not be verified. Please check the PIN code and address.",
            errors=result.errors,
        )


def normalize_recipient_email(value):
    return (value or "").strip().lower()


def recipient_claim_order(recipients):
    """Lock shared claims consistently, retaining each original product slot."""
    return sorted(enumerate(recipients), key=lambda entry: (
        normalize_recipient_email(entry[1]["email"]),
        allocation_card_type(entry[1].get("card_type", DIGITAL_CARD_TYPE)),
    ))


def checkout_product_slots(lines):
    try:
        return recipient_product_slots(lines)
    except ValueError:
        raise CheckoutError("Choose between 1 and 10 supported cards.", errors={"quantity": ["Must be from 1 to 10."]})


def is_recipient_email_available(email, buyer_email="", *, checkout_session_id=None, card_type=DIGITAL_CARD_TYPE, profile_configuration="INDIVIDUAL", repeat_source_id=None):
    normalized_email = normalize_recipient_email(email)
    from .reservations import expire_test_reservations
    expire_test_reservations(normalized_email)
    buyer_email = normalize_recipient_email(buyer_email)
    purpose = allocation_card_type(card_type)
    if not purpose:
        return False
    if repeat_source_id:
        from orders.repeat_purchases import validate_repeat_source
        try:
            source = validate_repeat_source(repeat_source_id, buyer_email, card_type=card_type)
            return normalize_recipient_email(source.user.email) == normalized_email
        except ValueError:
            return False
    shared_self = profile_configuration == "SHARED" and buyer_email == normalized_email and bool(buyer_email)
    # Review destinations belong to paid slots. An existing Review order or
    # physical card for this account does not claim future destinations.
    if purpose == REVIEW_CARD_TYPE or shared_self:
        if _recipient_email_is_admin(normalized_email):
            return False
        holds = RecipientEmailReservation.objects.filter(allocation__normalized_email=normalized_email).filter(
            Q(allocation__card_type=purpose) | Q(allocation__card_type=""))
        live = CheckoutSession.objects.exclude(status__in=(CheckoutSession.Status.FAILED, CheckoutSession.Status.FULFILLED)).values("public_id")
        holds = holds.filter(checkout_session_id__in=live)
        if checkout_session_id:
            holds = holds.exclude(checkout_session_id=checkout_session_id)
        return not holds.exists()
    # Blank legacy claims protect both categories until their product is known.
    allocations = RecipientEmailAllocation.objects.filter(normalized_email=normalized_email).filter(
        Q(card_type=purpose) | Q(card_type=""),
    )
    for allocation in allocations:
        if _allocation_has_recipient_order(allocation):
            return False
        reservations = _live_recipient_reservations(allocation)
        if checkout_session_id and buyer_email == normalize_recipient_email(allocation.owner_email):
            reservations = reservations.exclude(checkout_session_id=checkout_session_id)
        if reservations.exists():
            return False
    if _recipient_email_has_assigned_card(normalized_email, card_type=card_type):
        return False
    # Older paid slots can predate email claims. They remain authoritative;
    # never make an existing allocation disappear just because its FK is null.
    historical_slots = OrderRecipient.objects.annotate(normalized_email=Lower(Trim("email"))).filter(
        normalized_email=normalized_email,
        order__payment_status__in=(Order.PaymentStatus.PAID, Order.PaymentStatus.PENDING),
    ).exclude(order__status=Order.Status.CANCELLED).select_related("order", "assigned_card")
    for recipient in historical_slots:
        existing_type = recipient_card_type(recipient)
        if not existing_type or allocation_card_type(existing_type) == purpose:
            return False
    return True


def _allocation_has_recipient_order(allocation):
    # Keep paid and pending fulfilment slots protected before a physical card
    # is assigned. Cancelled/failed/refunded history alone is not a claim.
    return allocation.recipients.exclude(order__status=Order.Status.CANCELLED).filter(
        order__payment_status__in=(Order.PaymentStatus.PAID, Order.PaymentStatus.PENDING),
    ).exists()


def _live_recipient_reservations(allocation):
    # The UUID is not a foreign key, so partial historical cleanup can leave
    # orphan reservations. Creation of a session and its holds is atomic;
    # a missing session cannot be paid or fulfilled. Ignore that stale hold
    # without deleting history, while protecting every existing live session.
    live_sessions = CheckoutSession.objects.exclude(
        status__in=(CheckoutSession.Status.FAILED, CheckoutSession.Status.FULFILLED),
    ).values("public_id")
    return allocation.reservations.filter(checkout_session_id__in=live_sessions)


def _recipient_email_is_admin(normalized_email):
    return User.objects.annotate(normalized_email=Lower(Trim("email"))).filter(
        normalized_email=normalized_email,
        role=User.Role.ADMIN,
    ).exists()


def _recipient_email_has_assigned_card(normalized_email, *, card_type=DIGITAL_CARD_TYPE):
    if _recipient_email_is_admin(normalized_email):
        return True
    card_types = (REVIEW_CARD_TYPE,) if allocation_card_type(card_type) == REVIEW_CARD_TYPE else DIGITAL_CARD_TYPES
    if OrderRecipient.objects.annotate(normalized_email=Lower(Trim("email"))).filter(
        normalized_email=normalized_email,
        assigned_card__isnull=False,
        assigned_card__card_type__in=card_types,
    ).exists():
        return True
    # Match assignment policy: ownership survives a status change. Even a
    # legacy owned row labelled UNASSIGNED must not allow a duplicate sale.
    return User.objects.annotate(normalized_email=Lower(Trim("email"))).filter(
        normalized_email=normalized_email,
        nfc_cards__card_type__in=card_types,
    ).exists()


def _recipient_email_conflict(index, email):
    detail = f"{RECIPIENT_EMAIL_ALLOCATED_MESSAGE} Recipient: {email}."
    return CheckoutError(
        RECIPIENT_EMAIL_ALLOCATED_MESSAGE,
        errors={"recipients": {str(index): {"email": [detail]}}},
    )


def _is_sqlite_lock_error(exc):
    return connection.vendor == "sqlite" and "locked" in str(exc).lower()


def retry_payment_write(operation):
    @wraps(operation)
    def retry(*args, **kwargs):
        for attempt in range(5):
            try:
                return operation(*args, **kwargs)
            except OperationalError as exc:
                if not _is_sqlite_lock_error(exc) or connection.in_atomic_block or attempt == 4:
                    raise
                time.sleep(0.05 * (attempt + 1))
    return retry


def _locked_recipient_email_allocation(email, purpose):
    allocation = RecipientEmailAllocation.objects.select_for_update().filter(
        normalized_email=email,
    ).filter(Q(card_type=purpose) | Q(card_type="")).order_by("-card_type", "pk").first()
    if (purpose == REVIEW_CARD_TYPE and allocation and not allocation.card_type
            and _allocation_has_recipient_order(allocation)):
        # Leave older ambiguous orders under the existing claim so a new
        # Review purchase never changes eligibility for a digital profile.
        return None
    return allocation


def claim_recipient_email(email, buyer_email, *, index=0, card_type=DIGITAL_CARD_TYPE, profile_configuration="INDIVIDUAL", repeat_source_id=None, checkout_session_id=None):
    normalized_email = normalize_recipient_email(email)
    purpose = allocation_card_type(card_type)
    if not purpose:
        raise CheckoutError("Choose a supported card product.")
    try:
        with transaction.atomic():
            if repeat_source_id:
                from orders.repeat_purchases import validate_repeat_source
                try:
                    source = validate_repeat_source(repeat_source_id, buyer_email, card_type=card_type)
                except ValueError as exc:
                    raise CheckoutError(str(exc), status=409)
                if normalize_recipient_email(source.user.email) != normalized_email:
                    raise CheckoutError("Invalid repeat purchase recipient.")
            allocation = _locked_recipient_email_allocation(normalized_email, purpose)
            if repeat_source_id and allocation is not None:
                return allocation
            if not repeat_source_id and not is_recipient_email_available(
                normalized_email, buyer_email, card_type=card_type, profile_configuration=profile_configuration,
                checkout_session_id=checkout_session_id,
            ):
                raise _recipient_email_conflict(index, normalized_email)
            if allocation is not None:
                allocation.owner_email = normalize_recipient_email(buyer_email)
                allocation.card_type = purpose
                allocation.save(update_fields=["owner_email", "card_type"])
                return allocation
            return RecipientEmailAllocation.objects.create(
                normalized_email=normalized_email,
                owner_email=normalize_recipient_email(buyer_email),
                card_type=purpose,
            )
    except IntegrityError:
        raise _recipient_email_conflict(index, normalized_email)


def reserve_recipient_emails(checkout_session_id, recipients, buyer_email):
    normalized_buyer_email = normalize_recipient_email(buyer_email)
    for attempt in range(5):
        try:
            with transaction.atomic():
                reserved = set()
                for index, recipient in recipient_claim_order(recipients):
                    normalized_email = normalize_recipient_email(recipient["email"])
                    card_type = recipient.get("card_type", DIGITAL_CARD_TYPE)
                    claim_key = (normalized_email, allocation_card_type(card_type))
                    if claim_key in reserved:
                        continue
                    allocation = claim_recipient_email(
                        normalized_email, normalized_buyer_email, index=index,
                        card_type=card_type, profile_configuration=recipient.get("profile_configuration", "INDIVIDUAL"), repeat_source_id=recipient.get("repeat_source_id"),
                    )
                    RecipientEmailReservation.objects.create(
                        allocation=allocation,
                        checkout_session_id=checkout_session_id,
                    )
                    reserved.add(claim_key)
            return
        except CheckoutError:
            raise
        except IntegrityError:
            raise CheckoutError(
                RECIPIENT_EMAIL_ALLOCATED_MESSAGE,
                errors={"recipients": [RECIPIENT_EMAIL_ALLOCATED_MESSAGE]},
            )
        except OperationalError as exc:
            if not _is_sqlite_lock_error(exc) or connection.in_atomic_block or attempt == 4:
                raise
            time.sleep(0.05 * (attempt + 1))


def release_checkout_reservations(session):
    with transaction.atomic():
        if session.status == CheckoutSession.Status.FULFILLED or session.order_id:
            return
        RecipientEmailReservation.objects.filter(checkout_session_id=session.public_id).delete()


def fail_checkout_session(session):
    with transaction.atomic():
        locked_session = CheckoutSession.objects.select_for_update().get(pk=session.pk)
        if locked_session.status == CheckoutSession.Status.CREATED:
            locked_session.status = CheckoutSession.Status.FAILED
            locked_session.save(update_fields=["status", "updated_at"])
        release_checkout_reservations(locked_session)


def _review_business_details(raw, errors, *, required):
    # Previously created payment sessions have neither field. New sessions
    # store the canonical URL so callbacks never need to expand a short link.
    if not required and "business_name" not in raw and "google_review_url" not in raw:
        return {}
    from nfc_cards.review_urls import validate_review_url

    name = raw.get("business_name")
    if not isinstance(name, str) or not name.strip() or len(name.strip()) > 150 or any(ord(c) < 32 or ord(c) == 127 for c in name):
        errors["business_name"] = ["Enter a business name of at most 150 characters."]
    destination = ""
    try:
        destination = validate_review_url(raw.get("google_review_url", ""), expand_short_links=required)
        if not destination:
            errors["google_review_url"] = ["Enter your Google Maps business link or direct Google Review link."]
    except ValidationError as exc:
        errors["google_review_url"] = exc.messages
    return {"business_name": name.strip() if isinstance(name, str) else "", "google_review_url": destination}


def validate_recipients(raw_recipients, total_quantity, buyer_email="", *, checkout_session_id=None, indian_mobile=True, product_slots=None, require_review_details=True):
    """Validate recipient contacts and the settings for new Review groups.

    ``indian_mobile`` (the default for every new checkout/order) requires each
    recipient phone to be an Indian mobile number and stores it as the bare
    10 digits. ``_fulfill`` passes False when re-checking a session that was
    already validated and paid for, so sessions created before this rule
    existed are not stranded after payment.
    """
    if type(total_quantity) is not int or not 1 <= total_quantity <= MAX_LINE_QUANTITY:
        raise CheckoutError("Choose between 1 and 10 cards.", errors={"quantity": ["Must be an integer from 1 to 10."]})
    recipient_count = len(product_slots) if product_slots is not None else total_quantity
    if not isinstance(raw_recipients, list) or len(raw_recipients) != recipient_count:
        raise CheckoutError(
            "Enter recipient details for every card.",
            errors={"recipients": [f"Exactly {total_quantity} recipient entries are required."]},
        )
    if product_slots is not None and sum(slot.get("quantity", 1) for slot in product_slots) != total_quantity:
        raise CheckoutError("Recipient quantities do not match the purchased products.")
    cleaned = []
    for index, raw in enumerate(raw_recipients, start=1):
        if not isinstance(raw, dict):
            raise CheckoutError("Recipient details are invalid.", errors={"recipients": [f"Recipient {index} is invalid."]})
        slot = product_slots[index - 1] if product_slots is not None else {"card_type": DIGITAL_CARD_TYPE}
        if slot.get("repeat_source_id"):
            from orders.repeat_purchases import validate_repeat_source
            try:
                source = validate_repeat_source(slot["repeat_source_id"], buyer_email, card_type=slot["card_type"])
            except ValueError as exc:
                raise CheckoutError(str(exc), status=409)
            if slot.get("profile_configuration") != "SHARED":
                raise CheckoutError("Invalid repeat purchase configuration.")
            if raw.get("email") and normalize_recipient_email(raw["email"]) != normalize_recipient_email(source.user.email):
                raise CheckoutError("Existing recipient details cannot be changed.")
            cleaned.append({"full_name": source.name, "email": normalize_recipient_email(source.user.email),
                            "phone": source.phone or source.user.phone or "", **slot})
            continue
        name = raw.get("full_name", "")
        email = raw.get("email", "")
        phone = raw.get("phone", "")
        name = name.strip() if isinstance(name, str) else ""
        email = normalize_recipient_email(email) if isinstance(email, str) else ""
        phone = phone.strip() if isinstance(phone, str) else ""
        errors = {}
        if not name or len(name) > 150 or not any(c.isalpha() for c in name) or any(ord(c) < 32 or ord(c) == 127 for c in name):
            errors["full_name"] = ["Enter a full name of at most 150 characters."]
        try:
            validate_email(email)
            if len(email) > 254:
                raise ValidationError("Email too long")
        except ValidationError:
            errors["email"] = ["Enter a valid email address."]
        if indian_mobile:
            normalized_phone = normalize_recipient_mobile(phone)
            if normalized_phone is None:
                errors["phone"] = [RECIPIENT_PHONE_INVALID_MESSAGE]
        else:
            digits = re.sub(r"\D", "", phone)
            if not re.fullmatch(r"\+?[0-9 ().-]+", phone) or not 7 <= len(digits) <= 15 or len(phone) > 20:
                errors["phone"] = ["Enter a phone number with 7 to 15 digits; a country code is allowed."]
            normalized_phone = ("+" if phone.startswith("+") else "") + digits
        review = _review_business_details(raw, errors, required=require_review_details) if not errors and slot["card_type"] == REVIEW_CARD_TYPE else {}
        if errors:
            raise CheckoutError(f"Please check recipient {index}.", errors={"recipients": {str(index - 1): errors}})
        card_type = slot["card_type"]
        if card_type not in CARD_TYPES:
            raise CheckoutError("Choose a supported card product.")
        if raw.get("card_type") is not None and raw["card_type"] != card_type:
            raise CheckoutError("Recipient product does not match the purchased card.", errors={"recipients": {str(index - 1): {"card_type": ["Product mismatch."]}}})
        product_id = slot.get("product_id")
        if product_id and raw.get("product_id") is not None and str(raw["product_id"]).upper() != str(product_id).upper():
            raise CheckoutError("Recipient product does not match the purchased card.", errors={"recipients": {str(index - 1): {"product_id": ["Product mismatch."]}}})
        cleaned.append({"full_name": name, "email": email, "phone": normalized_phone, "card_type": card_type, "profile_configuration": slot.get("profile_configuration", "INDIVIDUAL"), "quantity": slot.get("quantity", 1), "shared_group": slot.get("shared_group", ""), **review})
        if product_id:
            cleaned[-1]["product_id"] = product_id
    seen_emails = {}
    for index, recipient in enumerate(cleaned):
        identity = (recipient["email"], allocation_card_type(recipient["card_type"]))
        new_review = identity[1] == REVIEW_CARD_TYPE and not recipient.get("repeat_source_id")
        if identity in seen_emails and not (new_review and seen_emails[identity]):
            raise CheckoutError(
                "Use a different email address for each NFC card.",
                errors={"recipients": {str(index): {"email": ["Recipient emails must be unique for each card type within checkout."]}}},
            )
        if identity in seen_emails:
            # Same checkout and email claim, with a separate destination per slot.
            continue
        seen_emails[identity] = new_review
        if recipient.get("repeat_source_id"):
            continue
        if not is_recipient_email_available(
            recipient["email"],
            buyer_email,
            checkout_session_id=checkout_session_id,
            card_type=recipient["card_type"],
            profile_configuration=recipient.get("profile_configuration", "INDIVIDUAL"), repeat_source_id=recipient.get("repeat_source_id"),
        ):
            raise _recipient_email_conflict(index, recipient["email"])
    if User.objects.filter(role=User.Role.ADMIN).annotate(normalized_email=Lower("email")).filter(normalized_email__in=[r["email"] for r in cleaned]).exists():
        raise CheckoutError("An administrator account cannot be used as a card recipient. Please use a customer email.", errors={"recipients": ["Use customer email addresses for recipients."]})
    return cleaned


def validate_purchaser_contact(raw, *, default_name="", default_phone=""):
    """Validate contact snapshots without accepting a client-controlled identity.

    Older authenticated clients omit the object; preserve their established
    account/address fallback. New checkout forms send both required fields.
    """
    if raw is None:
        return {"full_name": default_name, "phone": default_phone}
    if not isinstance(raw, dict):
        raise CheckoutError("Please check your purchaser details.", errors={"purchaser_contact": ["Enter a name and phone number."]})
    name, phone = raw.get("full_name"), raw.get("phone")
    name = name.strip() if isinstance(name, str) else ""
    phone = phone.strip() if isinstance(phone, str) else ""
    digits = re.sub(r"\D", "", phone)
    errors = {}
    if not name or len(name) > 150 or not any(c.isalpha() for c in name) or any(ord(c) < 32 or ord(c) == 127 for c in name):
        errors["full_name"] = ["Enter your full name (up to 150 characters)."]
    if not re.fullmatch(r"\+?[0-9 ().-]+", phone) or not 7 <= len(digits) <= 15 or len(phone) > 20:
        errors["phone"] = ["Enter your phone number with 7 to 15 digits; a country code is allowed."]
    if errors:
        raise CheckoutError("Please check your purchaser details.", errors={"purchaser_contact": errors})
    return {"full_name": name, "phone": ("+" if phone.startswith("+") else "") + digits}


def create_checkout_session(
    *,
    customer=None,
    contact=None,
    purchaser_contact=None,
    address=None,
    address_id=None,
    items=None,
    recipients=None,
    email_token=None,
    phone_token=None,
    session_ref="",
    provider=CheckoutSession.Provider.RAZORPAY,
    defer_reservation=False,
    existing_profile_purchase=None,
):
    """Prices the checkout server-side, stores it as a CheckoutSession and
    opens the matching Razorpay order. Returns the session.

    Signed-in customer: their own server-side cart and one of their saved
    addresses (`address_id`). Guest: `contact` (full_name/email/phone),
    `address` (address fields), `items` ([{product_id, qty}]) and the
    verification token proving the email was OTP-verified (`email_token`;
    `phone_token` too when the mobile number was verified).

    `provider` DUMMY skips Razorpay entirely: the session is then paid with
    confirm_dummy_payment(). Only allowed when DUMMY_PAYMENTS_ENABLED."""
    if provider == CheckoutSession.Provider.DUMMY:
        if not dummy_payments_enabled():
            raise CheckoutError("Test payments aren't available here.", errors={"code": "dummy_payments_disabled"}, status=403)
    elif not razorpay.is_configured():
        raise CheckoutError("Online payment isn't available right now.", errors={"code": "payments_unavailable"}, status=503)

    promo_code = ""
    replacement = None
    total_quantity = 0
    if customer is not None:
        if address_id is None:
            raise CheckoutError("Please choose a delivery address.", errors={"address_id": ["Required."]})
        try:
            address_id = serializers.IntegerField(min_value=1, max_value=2**63 - 1).run_validation(address_id)
        except serializers.ValidationError:
            raise CheckoutError("Please choose a delivery address.", errors={"address_id": ["Invalid."]})
        saved = CustomerAddress.objects.filter(pk=address_id, customer=customer).first()
        if saved is None:
            raise CheckoutError("Please choose a delivery address.", errors={"address_id": ["Not found."]})
        try:
            address_errors = pincode_service.verify_saved_address(saved).errors
        except pincode_service.PincodeServiceUnavailable:
            raise CheckoutError(pincode_service.UNAVAILABLE_MESSAGE, status=503)
        if address_errors:
            raise CheckoutError(
                "Your delivery address could not be verified. Please update the PIN code or address and try again.",
                errors={"address_id": list(address_errors.values()), **address_errors},
            )
        address_values = {f: getattr(saved, f) for f in ADDRESS_FIELDS}
        address_values.update(latitude=saved.latitude, longitude=saved.longitude)
        if existing_profile_purchase is not None:
            from orders.repeat_checkout import selected_repeat_cart
            cart = selected_repeat_cart(customer, existing_profile_purchase)
            replacement = cart.replacement_target
        else:
            cart = get_or_create_cart(customer)
        lines = list(cart.items.all())
        if not lines:
            raise CheckoutError("Your cart is empty.")
        total_quantity = sum(int((item.qty or 0)) for item in lines)
        promo_code = cart.promo_code or ""
        selected_offer_id = cart.applied_offer_id
        contact_values = {
            "email": customer.email,
            **validate_purchaser_contact(purchaser_contact, default_name=customer.full_name or saved.full_name, default_phone=customer.phone or saved.phone),
        }
        pricing_customer, assume_new = customer, False
        verified = {"email_verified": True, "phone_verified": False}
    else:
        # The email is the future login and gets the credentials, so it must
        # be OTP-verified; a mobile token, when sent, must match the phone.
        if not verification.check_token(CheckoutVerification.Channel.EMAIL, contact["email"], email_token, session_ref):
            raise CheckoutError(
                "Please verify your email address with the code we send you.",
                errors={"code": "verification_required", "email": ["Not verified."]},
            )
        phone_verified = False
        if phone_token:
            if not verification.check_token(CheckoutVerification.Channel.SMS, contact["phone"], phone_token, session_ref):
                raise CheckoutError(
                    "Please verify your mobile number again.",
                    errors={"code": "verification_required", "phone": ["Not verified."]},
                )
            phone_verified = True
        verified = {"email_verified": True, "phone_verified": phone_verified}
        address_values = {f: (address or {}).get(f, "") for f in ADDRESS_FIELDS}
        address_values.update(latitude=(address or {}).get("latitude"), longitude=(address or {}).get("longitude"))
        _verify_address(SimpleNamespace(**address_values))
        lines = guest_lines(items)
        total_quantity = sum(int((line.qty or 0)) for line in lines)
        selected_offer_id = None
        contact_values = {
            "email": onboarding.normalize_email(contact["email"]),
            "full_name": contact["full_name"].strip(),
            "phone": contact["phone"].strip(),
        }
        # Priced for the account this email already has, if any; a brand-new
        # buyer has never ordered, so the first-order discount applies.
        pricing_customer = onboarding.find_customer_by_email(contact_values["email"])
        if pricing_customer is not None and pricing_customer.role != User.Role.CUSTOMER:
            raise CheckoutError("Please use a customer email address for this purchase.", errors={"contact": {"email": ["Administrator accounts cannot use customer checkout."]}})
        assume_new = pricing_customer is None

    delivery_phone = saved.phone if customer is not None else (address or {}).get("phone", contact_values["phone"])
    if not isinstance(delivery_phone, str) or not re.fullmatch(r"\+?[0-9 ().-]{7,20}", delivery_phone.strip()) or not 7 <= len(re.sub(r"\D", "", delivery_phone)) <= 15:
        raise CheckoutError("A valid delivery phone number is required.", errors={"address": {"phone": ["Enter a phone number with 7 to 15 digits."]}})
    validated_recipients = [replacement_recipient(replacement, lines)] if replacement else validate_recipients(
        recipients, total_quantity, contact_values["email"],
        product_slots=checkout_product_slots(lines),
    )

    try:
        priced_items, subtotal = price_lines(
            lines, customer=pricing_customer, promo_code=promo_code or None, selected_offer_id=selected_offer_id
        )
    except ProductUnavailable as exc:
        raise CheckoutError(f"{exc.name} is no longer available. Please remove it from your cart to continue.")
    first_order = calculate_first_order_discount(subtotal, pricing_customer, assume_eligible=assume_new)

    session_values = {
        "provider": provider,
        "customer": customer,
        **contact_values,
        **verified,
        **address_values,
        "lines": serialize_priced_lines(priced_items),
        "recipients": validated_recipients,
        "delivery_phone": delivery_phone.strip(),
        "promo_code": promo_code,
        "subtotal": subtotal,
        "first_order_discount_percentage": first_order["percentage"],
        "first_order_discount_amount": first_order["discount_amount"] if first_order["is_first_order"] else None,
        "amount": first_order["final_amount"],
        "shipping": Decimal("0"),
    }
    if replacement:
        from .reservations import expire_test_reservations, reservation_lifetime

        if provider == CheckoutSession.Provider.DUMMY:
            expire_test_reservations()
        else:
            # A crashed worker can leave a session whose gateway order was never
            # handed to the browser. Reconcile normally if a gateway ID appeared.
            abandoned = replacement.card.replacement_checkouts.filter(
                status=CheckoutSession.Status.CREATED, provider=CheckoutSession.Provider.RAZORPAY,
                razorpay_order_id__isnull=True,
                created_at__lte=timezone.now() - timedelta(seconds=reservation_lifetime()),
            ).first()
            if abandoned:
                cancel_checkout_session(abandoned.public_id)
    for attempt in range(5):
        try:
            with transaction.atomic():
                if replacement:
                    from orders.models import lock_sqlite_order_writes
                    from orders.replacements import select_replacement

                    lock_sqlite_order_writes()
                    try:
                        current = select_replacement(replacement.card.pk, customer, lock=True)
                    except ValueError as exc:
                        raise CheckoutError(str(exc), status=409) from exc
                    if replacement_recipient(current, lines) != validated_recipients[0]:
                        raise CheckoutError("The replacement details changed. Please review the order again.", status=409)
                    existing = current.card.replacement_checkouts.filter(status=CheckoutSession.Status.CREATED).first()
                    if existing:
                        if (all(getattr(existing, field) == value for field, value in session_values.items())
                                and (existing.provider == CheckoutSession.Provider.DUMMY or existing.razorpay_order_id)):
                            return existing
                        raise CheckoutError("A payment attempt is already open. Use the same delivery and discount details to resume it.", status=409)
                    session_values["replacement_for_id"] = current.card.pk
                session = CheckoutSession.objects.create(**session_values)
                # A local test-payment summary is not a payment attempt. Real
                # gateway sessions still claim before creating their gateway order.
                if not replacement and not (provider == CheckoutSession.Provider.DUMMY and defer_reservation):
                    reserve_recipient_emails(session.public_id, validated_recipients, contact_values["email"])
            break
        except OperationalError as exc:
            if not _is_sqlite_lock_error(exc) or attempt == 4:
                raise
            time.sleep(0.05 * (attempt + 1))
    if provider == CheckoutSession.Provider.DUMMY:
        return session
    try:
        rp_order = razorpay.create_order(
            session.amount_paise, receipt=str(session.public_id), notes={"checkout": str(session.public_id)}
        )
    except razorpay.RazorpayNotConfigured:
        fail_checkout_session(session)
        raise CheckoutError("Online payment isn't available right now.", errors={"code": "payments_unavailable"}, status=503)
    except razorpay.RazorpayError:
        fail_checkout_session(session)
        raise CheckoutError("We couldn't start the payment. Please try again in a moment.", status=502)
    session.razorpay_order_id = rp_order["id"]
    if replacement:
        if not CheckoutSession.objects.filter(pk=session.pk, status=CheckoutSession.Status.CREATED).update(
            razorpay_order_id=session.razorpay_order_id,
        ):
            raise CheckoutError("This payment attempt expired. Please try again.", status=409)
    else:
        session.save(update_fields=["razorpay_order_id"])
    return session


def dummy_payments_enabled():
    """Temporary test payments — see settings.DUMMY_PAYMENTS_ENABLED."""
    return bool(getattr(settings, "DUMMY_PAYMENTS_ENABLED", False))


def _provision_user(session):
    """(user, account_created). Safe against two payments for the same new
    email landing at once — the loser of the unique-email race just uses
    the account the winner created."""
    if session.customer_id:
        return session.customer, False
    try:
        with transaction.atomic():
            return onboarding.provision_customer(email=session.email, full_name=session.full_name, phone=session.phone, create_profile=False, email_verified=True)
    except IntegrityError:
        return onboarding.find_customer_by_email(session.email), False


PAYMENT_METHOD_FOR_PROVIDER = {
    CheckoutSession.Provider.RAZORPAY: Order.PaymentMethod.RAZORPAY,
    CheckoutSession.Provider.DUMMY: Order.PaymentMethod.DUMMY,
}


def replacement_recipient(target, lines):
    slots = checkout_product_slots(lines)
    if len(slots) != 1:
        raise CheckoutError("A replacement must include one physical card.")
    slot = slots[0]
    source_id = target.source.pk if target.source else None
    if (slot["quantity"] != 1 or slot["repeat_source_id"] != source_id
            or slot["card_type"] != target.card.card_type or slot["profile_configuration"] != target.configuration):
        raise CheckoutError("The replacement details changed. Please review the order again.", status=409)
    owner = target.card.user
    return {**slot, "full_name": owner.full_name, "email": normalize_recipient_email(owner.email), "phone": owner.phone}


def _fulfill(session, *, via, payment_ref=None):
    """Turns a paid, row-locked CheckoutSession into the real order — exactly
    once (a FULFILLED session just returns). Must run inside the caller's
    transaction. The order starts as Pending with payment Paid; the customer
    account (new ones pending password setup) is linked now. Purchaser
    setup is dispatched after commit; recipient setup keeps its existing
    Processing lifecycle (accounts/onboarding.py)."""
    if session.status == CheckoutSession.Status.FULFILLED:
        onboarding.start_purchaser_setup(session.order, session)
        return False
    if session.status == CheckoutSession.Status.FAILED:
        raise CheckoutError("This checkout can no longer be paid. Please start again.", status=409)

    replacement = None
    if session.replacement_for_id:
        from orders.replacements import select_replacement

        if session.customer_id is None:
            raise CheckoutError("The replacement purchaser is unavailable.", status=409)
        try:
            replacement = select_replacement(session.replacement_for_id, session.customer, lock=True)
        except ValueError as exc:
            raise CheckoutError(str(exc), status=409) from exc
    recipients = session.recipients or [{"full_name": session.full_name, "email": session.email, "phone": session.phone}]
    validated_recipients = [replacement_recipient(replacement, session.lines)] if replacement else validate_recipients(
        recipients,
        sum(int(line.get("qty", 0)) for line in session.lines),
        session.email,
        checkout_session_id=session.public_id,
        indian_mobile=False,
        product_slots=checkout_product_slots(session.lines),
        require_review_details=False,
    )

    user, account_created = _provision_user(session)
    method = PAYMENT_METHOD_FOR_PROVIDER[session.provider]

    # Lock the product-specific claims before inserting paid recipient rows.
    # This also supports a pre-upgrade payment callback without inventing a
    # new order or treating our own freshly inserted recipient as a conflict.
    allocations = [None] * len(validated_recipients)
    for index, recipient in recipient_claim_order(validated_recipients):
        purpose = allocation_card_type(recipient["card_type"])
        allocation = _locked_recipient_email_allocation(recipient["email"], purpose)
        if replacement:
            if allocation is None:
                allocation, _ = RecipientEmailAllocation.objects.get_or_create(
                    normalized_email=recipient["email"], card_type=purpose,
                    defaults={"owner_email": recipient["email"]},
                )
        elif allocation is None:
            allocation = claim_recipient_email(
                recipient["email"], session.email, index=index, card_type=recipient["card_type"], profile_configuration=recipient.get("profile_configuration", "INDIVIDUAL"), repeat_source_id=recipient.get("repeat_source_id"),
                checkout_session_id=session.public_id,
            )
        elif not is_recipient_email_available(
            recipient["email"], session.email,
            checkout_session_id=session.public_id, card_type=recipient["card_type"], profile_configuration=recipient.get("profile_configuration", "INDIVIDUAL"), repeat_source_id=recipient.get("repeat_source_id"),
        ):
            raise _recipient_email_conflict(index, recipient["email"])
        elif not allocation.card_type:
            allocation.card_type = purpose
            allocation.save(update_fields=["card_type"])
        allocations[index] = allocation

    order = Order(
        customer=user,
        replacement_for_id=session.replacement_for_id,
        purchaser_name=session.full_name,
        purchaser_email=session.email,
        purchaser_phone=session.phone,
        delivery_phone=session.delivery_phone or session.phone,
        amount=session.amount,
        first_order_discount_percentage=session.first_order_discount_percentage,
        first_order_discount_amount=session.first_order_discount_amount,
        shipping=session.shipping,
        payment_method=method,
        payment_status=Order.PaymentStatus.PAID,
        **compose_shipping_snapshot(session),
    )
    order.save()
    OrderItem.objects.bulk_create(
        [
            OrderItem(
                order=order,
                product_id=line["product_id"],
                name=line["name"],
                card_type=line["card_type"],
                color=line["color"],
                qty=line["qty"],
                repeat_source_id=line.get("repeat_source_id"),
                profile_configuration=line.get("profile_configuration", "INDIVIDUAL"),
                pricing_tier=line["pricing_tier"],
                price=Decimal(line["unit_price"]),
                original_price=Decimal(line["original_price"]) if line["original_price"] else None,
                discount_type=line["discount_type"],
                discount_value=Decimal(line["discount_value"]) if line["discount_value"] else None,
                discount_amount=Decimal(line["discount_amount"]) if line["discount_amount"] else None,
                promo_code_used=line["promo_code_used"],
                applied_offer_id=line["applied_offer_id"],
            )
            for line in session.lines
        ]
    )
    create_order_recipients(order, validated_recipients, allocations, replacement=replacement)
    RecipientEmailReservation.objects.filter(checkout_session_id=session.public_id).delete()
    if not replacement:
        onboarding.ensure_recipient_accounts(order)
    Transaction.objects.create(order=order, amount=session.total, method=method, status=Order.PaymentStatus.PAID)

    if account_created:
        CustomerAddress.objects.create(
            customer=user,
            label="Home",
            full_name=session.full_name,
            phone=session.delivery_phone or session.phone,
            is_default=True,
            latitude=session.latitude,
            longitude=session.longitude,
            **{f: getattr(session, f) for f in ADDRESS_FIELDS},
        )
        CustomerOnboarding.objects.filter(user=user, source_order__isnull=True).update(source_order=order)
    if session.customer_id and not all(line.get("purchase_flow") == "existing_profile" for line in session.lines):
        clear_cart(session.customer)

    session.status = CheckoutSession.Status.FULFILLED
    session.order = order
    session.razorpay_payment_id = payment_ref
    session.fulfilled_via = via
    session.paid_at = timezone.now()
    session.save(update_fields=["status", "order", "razorpay_payment_id", "fulfilled_via", "paid_at"])
    onboarding.start_purchaser_setup(order, session)
    logger.info(
        "payments.fulfilled session=%s order=%s via=%s provider=%s new_account=%s",
        session.public_id, order.pk, via, session.provider, account_created,
    )
    return account_created


@retry_payment_write
def fulfill_checkout(razorpay_order_id, razorpay_payment_id, *, via):
    """Razorpay: called by both the verify endpoint and the webhook; the row
    lock and the status check make retries/duplicates a no-op that returns
    the existing order. Returns (session, account_created)."""
    with transaction.atomic():
        from orders.models import lock_sqlite_order_writes
        lock_sqlite_order_writes()
        session = CheckoutSession.objects.select_for_update().filter(razorpay_order_id=razorpay_order_id).first()
        if session is None:
            raise CheckoutError("Unknown payment.", status=404)
        account_created = _fulfill(session, via=via, payment_ref=razorpay_payment_id)
    return session, account_created


@retry_payment_write
def confirm_dummy_payment(checkout_id, *, amount_paise=None):
    """Temporary test payment for a DUMMY CheckoutSession. Re-checks that test
    payments are enabled and, when `amount_paise` is sent, that it equals the
    server-priced amount. Confirming the same checkout again (double click,
    refresh) returns the order already created. Returns (session,
    account_created)."""
    if not dummy_payments_enabled():
        raise CheckoutError("Test payments aren't available here.", errors={"code": "dummy_payments_disabled"}, status=403)
    try:
        checkout_uuid = uuid.UUID(str(checkout_id))
    except ValueError:
        raise CheckoutError("This checkout wasn't found. Please start again.", status=404)
    from .reservations import expire_test_reservations
    expire_test_reservations()
    with transaction.atomic():
        from orders.models import lock_sqlite_order_writes
        lock_sqlite_order_writes()
        session = (
            CheckoutSession.objects.select_for_update()
            .filter(public_id=checkout_uuid, provider=CheckoutSession.Provider.DUMMY)
            .first()
        )
        if session is None:
            raise CheckoutError("This checkout wasn't found. Please start again.", status=404)
        if session.status == CheckoutSession.Status.FAILED:
            raise CheckoutError("This checkout can no longer be paid. Please start again.", status=409)
        if amount_paise is not None and int(amount_paise) != session.amount_paise:
            raise CheckoutError("The order amount changed. Please review your order and try again.", errors={"code": "amount_mismatch"}, status=409)
        if (session.status == CheckoutSession.Status.CREATED and not session.replacement_for_id
                and not RecipientEmailReservation.objects.filter(checkout_session_id=session.public_id).exists()):
            # Acquire under the same transaction/locks as fulfillment. Concurrent
            # summaries are harmless; only one independent allocation can commit.
            reserve_recipient_emails(session.public_id, session.recipients, session.email)
        account_created = _fulfill(session, via="dummy", payment_ref=f"TEST-{session.public_id.hex[:20].upper()}")
    return session, account_created


def mark_failed(razorpay_order_id):
    session = CheckoutSession.objects.filter(razorpay_order_id=razorpay_order_id, status=CheckoutSession.Status.CREATED).first()
    if session is not None:
        try:
            cancel_checkout_session(session.public_id)
        except CheckoutError:
            logger.warning("payments.failure.reconciliation_pending session=%s", session.public_id)


def cancel_checkout_session(checkout_id):
    try:
        checkout_uuid = uuid.UUID(str(checkout_id))
    except (TypeError, ValueError):
        raise CheckoutError("This checkout wasn't found. Please start again.", status=404)

    with transaction.atomic():
        session = CheckoutSession.objects.select_for_update().filter(public_id=checkout_uuid).first()
        if session is None:
            raise CheckoutError("This checkout wasn't found. Please start again.", status=404)
        if session.status != CheckoutSession.Status.CREATED:
            return {"released": session.status == CheckoutSession.Status.FAILED, "status": session.status}
        if session.provider == CheckoutSession.Provider.RAZORPAY and session.razorpay_order_id:
            # Dismissal is not evidence of payment failure. Reconcile first;
            # an order which remains payable must retain its reservation.
            try:
                payment_state = razorpay.checkout_state(session.razorpay_order_id)
            except razorpay.RazorpayError:
                raise CheckoutError("Payment status is uncertain. Your reservation is retained until reconciliation.", status=503)
            if payment_state.get("captured"):
                payment = payment_state["captured"]
                if int(payment.get("amount", -1)) != session.amount_paise or payment.get("currency") != session.currency:
                    raise CheckoutError("Payment reconciliation requires review.", status=409)
                _fulfill(session, via="reconciliation", payment_ref=payment["id"])
                return {"released": False, "status": session.status}
            if not payment_state.get("terminal"):
                return {"released": False, "status": "PENDING"}
        session.status = CheckoutSession.Status.FAILED
        session.save(update_fields=["status", "updated_at"])
        release_checkout_reservations(session)
        return {"released": True, "status": session.status}
