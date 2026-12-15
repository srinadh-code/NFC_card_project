"""Owner-scoped Google Review settings and real, product-separated scan events."""
import re
from datetime import timedelta

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Count, Exists, OuterRef, Q
from django.http import HttpResponseRedirect
from django.utils import timezone
from django.utils.cache import add_never_cache_headers
from rest_framework import serializers
from rest_framework.views import APIView

from accounts.roles import is_recipient
from analytics.models import TapEvent
from analytics.tracking import _device_from_user_agent, _visitor_hash
from common.card_products import DIGITAL_CARD_TYPES, recipient_card_type
from common.permissions import IsCustomerRole
from common.response import error, success
from orders.models import Order, OrderRecipient, Transaction
from profiles.models import Profile

from .models import NfcCard
from .serializers import NfcCardSerializer
from .review_urls import validate_review_url
from .review_groups import card_review_destination, review_card_is_active, review_groups, saved_review_destination


def digital_content_condition():
    return (Q(company__gt="") | Q(designation__gt="") | Q(bio__gt="") | Q(website__gt="") |
            Q(address__gt="") | Q(avatar__gt="") | Q(cover_image__gt="") | ~Q(selected_template="classic") |
            Q(social_links__enabled=True, social_links__url__gt="") |
            Q(custom_links__enabled=True, custom_links__url__gt="") | Q(custom_fields__value__gt=""))


def digital_profiles(queryset):
    """Hide internal compatibility profiles of Review-only recipients in Admin Profiles."""
    ref = OuterRef("user_id")
    paid = OrderRecipient.objects.filter(user_id=ref, order__payment_status="PAID").exclude(order__status="CANCELLED")
    cards = NfcCard.objects.filter(user_id=ref)
    return queryset.alias(
        _review_owner=Exists(paid.filter(card_type="REVIEW")) | Exists(cards.filter(card_type="REVIEW")),
        _digital_owner=Exists(paid.filter(card_type__in=DIGITAL_CARD_TYPES)) | Exists(cards.filter(card_type__in=DIGITAL_CARD_TYPES)),
        _digital_content=Exists(Profile.objects.filter(user_id=ref).filter(digital_content_condition())),
        _legacy_digital=Exists(Order.objects.filter(customer_id=ref, payment_status="PAID", recipients__isnull=True,
                                                   items__card_type__in=DIGITAL_CARD_TYPES)),
    ).exclude(_review_owner=True, _digital_owner=False, _digital_content=False, _legacy_digital=False)


def product_access(user):
    if not getattr(user, "is_authenticated", False) or user.role != "CUSTOMER":
        return False, False
    if user.recipient_setup_required or (user.must_change_password and user.orders.exists()):
        return False, False
    cards = NfcCard.objects.filter(user=user)
    paid = OrderRecipient.objects.filter(user=user, order__payment_status=Order.PaymentStatus.PAID).exclude(
        order__status=Order.Status.CANCELLED
    ).annotate(_paid_ledger=Exists(Transaction.objects.filter(
        order_id=OuterRef("order_id"), status=Order.PaymentStatus.PAID,
    ))).select_related("order", "assigned_card").prefetch_related("order__items")
    rows = list(paid)
    types = {recipient_card_type(row) for row in rows}
    review = any(recipient_card_type(row) == "REVIEW" and row._paid_ledger for row in rows) or cards.filter(card_type="REVIEW").exists()
    digital = bool(types.intersection(DIGITAL_CARD_TYPES)) or cards.filter(card_type__in=DIGITAL_CARD_TYPES).exists()
    # Review configuration itself must never manufacture digital entitlement.
    digital = digital or Profile.objects.filter(user=user).filter(digital_content_condition()).exists()
    if "REVIEW" not in types and not cards.filter(card_type="REVIEW").exists():
        digital = digital or is_recipient(user)
    if not digital:
        digital = Order.objects.filter(customer=user, payment_status=Order.PaymentStatus.PAID, recipients__isnull=True,
                                       items__card_type__in=DIGITAL_CARD_TYPES).exists()
    return review, bool(digital)


class GoogleReviewSettingsSerializer(serializers.Serializer):
    business_name = serializers.CharField(max_length=150, allow_blank=True, required=False)
    google_review_url = serializers.CharField(max_length=2048, allow_blank=True, required=False)

    def validate_google_review_url(self, value):
        try:
            return validate_review_url(value, expand_short_links=True)
        except ValidationError as exc:
            raise serializers.ValidationError(exc.messages) from None


def _workspace(user, *, eligible, digital, group_id=None):
    cards = list(NfcCard.objects.filter(user=user, card_type="REVIEW")) if eligible else []
    profile = Profile.objects.filter(user=user).first() if eligible else None
    groups = review_groups(user.pk) if eligible else []
    # Recorded, invalid allocations must not become editable legacy destinations.
    allocated = set(OrderRecipient.objects.filter(assigned_card_id__in=[c.pk for c in cards]).values_list("assigned_card_id", flat=True))
    legacy = [card for card in cards if card.pk not in allocated]
    choices = [{"id": str(group["anchor"].pk), "configuration": group["item"].profile_configuration,
                "business_name": group["anchor"].review_business_name,
                "order_number": group["order"].order_number, "total_cards": len(group["members"])} for group in groups]
    if legacy or not groups:
        choices.append({"id": "legacy", "configuration": "INDIVIDUAL", "business_name": profile.google_review_business_name if profile else "",
                        "order_number": None, "total_cards": len(legacy)})
    selected = str(group_id) if group_id is not None else choices[0]["id"]
    if selected not in {choice["id"] for choice in choices}:
        raise serializers.ValidationError({"group_id": "Choose one of your Review destinations."})
    group = next((group for group in groups if str(group["anchor"].pk) == selected), None)
    if group:
        ids = {row.assigned_card_id for row in group["members"]}
        cards = [card for card in cards if card.pk in ids]
        destination = group["anchor"].review_url
        business_name = group["anchor"].review_business_name
    else:
        cards = legacy
        destination = profile.google_review_url if profile else ""
        business_name = profile.google_review_business_name if profile else ""
    configured = bool(saved_review_destination(destination))
    chosen = next((card for card in cards if card.status == NfcCard.Status.ACTIVE), cards[0] if cards else None)
    scan_url = (chosen.programming_url or "") if chosen else ""
    totals = TapEvent.objects.filter(customer=user, card_id__in=[card.pk for card in cards]).aggregate(
        taps=Count("pk", filter=Q(action=TapEvent.Action.REVIEW_TAP)),
        qr_scans=Count("pk", filter=Q(action=TapEvent.Action.REVIEW_QR_SCAN)),
    ) if eligible else {"taps": 0, "qr_scans": 0}
    return {
        "eligible": eligible, "digital_access": digital,
        "business_name": business_name,
        "group_id": selected, "groups": choices,
        "configuration": group["item"].profile_configuration if group else "INDIVIDUAL",
        "total_cards": len(group["members"]) if group else len(cards),
        "google_review_url": destination,
        "configured": configured,
        "cards": NfcCardSerializer(cards, many=True).data,
        "scan_url": scan_url, "qr_url": scan_url,
        "stats": {**totals, "total": totals["taps"] + totals["qr_scans"]},
    }


class GoogleReviewWorkspaceView(APIView):
    permission_classes = [IsCustomerRole]

    def get(self, request):
        eligible, digital = product_access(request.user)
        return success(_workspace(request.user, eligible=eligible, digital=digital, group_id=request.query_params.get("group_id")))

    def patch(self, request):
        eligible, digital = product_access(request.user)
        if not eligible:
            return error("A paid Google Review recipient allocation is required.", status=403)
        serializer = GoogleReviewSettingsSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        with transaction.atomic():
            # Serialize group edits and forbid ambiguous writes across multiple businesses.
            list(OrderRecipient.objects.select_for_update().filter(user=request.user, card_type="REVIEW").order_by("pk"))
            selected = request.data.get("group_id")
            workspace = _workspace(request.user, eligible=eligible, digital=digital, group_id=selected)
            if selected is None and len(workspace["groups"]) > 1:
                raise serializers.ValidationError({"group_id": "Select the Review destination to update."})
            if workspace["group_id"] == "legacy":
                target = Profile.ensure_for_user(request.user)
                fields = (("business_name", "google_review_business_name"), ("google_review_url", "google_review_url"))
            else:
                target = OrderRecipient.objects.get(pk=workspace["group_id"], user=request.user)
                fields = (("business_name", "review_business_name"), ("google_review_url", "review_url"))
            updates = []
            for source, field in fields:
                if source in serializer.validated_data:
                    setattr(target, field, serializer.validated_data[source])
                    updates.append(field)
            if updates:
                target.save(update_fields=[*updates, "updated_at"])
            return success(_workspace(request.user, eligible=eligible, digital=digital, group_id=workspace["group_id"]),
                           message="Google Review settings updated.")


@transaction.atomic
def resolve_review_card(request, card):
    response = _resolve_review_card(request, card)
    add_never_cache_headers(response)
    return response


def _resolve_review_card(request, card):
    # Serialize the short duplicate window across workers without changing
    # the existing digital event path or introducing another cache backend.
    card = NfcCard.objects.select_for_update(of=("self",)).select_related("user").get(pk=card.pk)
    if not review_card_is_active(card):
        return error("This review card is not active.", status=404)
    destination = card_review_destination(card)
    if not destination:
        return error("This review card has not been configured.", status=404)
    redirect = request.query_params.get("redirect") == "1"
    if request.method == "GET":
        action = TapEvent.Action.REVIEW_QR_SCAN if request.query_params.get("source") == "qr" else TapEvent.Action.REVIEW_TAP
        # A public route can report a pseudonymous proxy visitor for analytics.
        # It is independent of card, token and owner authorization.
        visitor_key = request.META.get("HTTP_X_NFC_VISITOR", "") if redirect else ""
        visitor = _visitor_hash(request, visitor_key=visitor_key if re.fullmatch(r"[0-9a-f]{64}", visitor_key) else "")
        recent = TapEvent.objects.filter(card=card, action=action, visitor_hash=visitor,
                                         created_at__gte=timezone.now() - timedelta(seconds=10)).exists()
        if not recent:
            TapEvent.objects.create(card=card, customer=card.user, action=action, visitor_hash=visitor,
                                    device=_device_from_user_agent(request.META.get("HTTP_USER_AGENT", "")))
    if redirect:
        return HttpResponseRedirect(destination)
    return success({"redirect_url": destination})
