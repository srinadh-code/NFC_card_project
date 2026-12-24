"""Admin order selection, transactional bulk assignment and manual programming."""
import hashlib

from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone
from rest_framework import serializers
from rest_framework.exceptions import ValidationError
from rest_framework.views import APIView

from accounts.onboarding import queue_card_assignment_emails
from admin_api.permissions import IsAdminRole
from admin_api.orders.services import assign_card_to_order
from common.pagination import StandardPagination
from common.response import error, success
from common.card_products import DIGITAL_CARD_TYPES
from nfc_cards.fulfilment import fulfilment_orders, item_recipient_groups, order_fulfilment, paid_orders
from nfc_cards.models import NfcCard
from nfc_cards.review_groups import card_review_destination, review_card_is_active, review_groups, review_groups_from_orders, review_programming_ready
from orders.models import Order, OrderRecipient
from .serializers import AdminCardWriteSerializer, NfcCardAdminSerializer


class AssignmentRow(serializers.Serializer):
    recipient_id = serializers.IntegerField(min_value=1)
    card_id = serializers.IntegerField(min_value=1, required=False)
    new_card = serializers.DictField(required=False)

    def validate(self, attrs):
        if ("card_id" in attrs) == ("new_card" in attrs):
            raise serializers.ValidationError("Choose inventory or register a new card for each slot.")
        return attrs


class AssignmentContext(serializers.Serializer):
    profile_id = serializers.IntegerField(min_value=1, required=False)
    review_group_id = serializers.IntegerField(min_value=1, max_value=2**63 - 1, required=False)


class AssignmentBatch(AssignmentContext):
    request_id = serializers.UUIDField()
    cards = AssignmentRow(many=True, allow_empty=False, max_length=10)


def assignment_context(request):
    context = AssignmentContext(data=request.query_params.dict())
    context.is_valid(raise_exception=True)
    return context.validated_data


class AdminAssignmentOrderListView(APIView):
    permission_classes = [IsAdminRole]

    def get(self, request):
        qs = paid_orders().filter(recipients__assigned_card__isnull=True, recipients__isnull=False)
        context = assignment_context(request)
        profile_id = context.get("profile_id")
        review_group_id = context.get("review_group_id")
        if profile_id:
            qs = qs.filter(recipients__profile_id=profile_id, recipients__assigned_card__isnull=True)
        if review_group_id:
            eligible_orders = [group["order"].pk for group in review_groups(anchor_id=review_group_id)
                               if any(row.assigned_card_id is None for row in group["members"])]
            qs = qs.filter(pk__in=eligible_orders)
        search = request.query_params.get("search", "").strip()
        if search:
            qs = qs.filter(Q(order_number__icontains=search) | Q(purchaser_name__icontains=search)
                           | Q(customer__full_name__icontains=search) | Q(recipients__name__icontains=search)
                           | Q(recipients__email__icontains=search) | Q(items__name__icontains=search))
        paginator = StandardPagination()
        page = paginator.paginate_queryset(fulfilment_orders(qs.distinct().order_by("-placed_at")), request)
        return paginator.get_paginated_response([order_fulfilment(order, review_group_id=review_group_id) for order in page])


class AdminOrderFulfilmentView(APIView):
    permission_classes = [IsAdminRole]

    def get(self, request, pk):
        review_group_id = assignment_context(request).get("review_group_id")
        order = fulfilment_orders(Order.objects.filter(pk=pk)).first()
        if order is None:
            return error("Order not found.", status=404)
        eligible = paid_orders().filter(pk=pk).exists()
        data = order_fulfilment(order, eligible=eligible, review_group_id=review_group_id)
        if review_group_id and not data["groups"]:
            return error("This order does not contain the selected eligible Review group.", status=404)
        return success({**data, "eligible": eligible})

    def post(self, request, pk):
        serializer = AssignmentBatch(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            assign_batch(pk, serializer.validated_data)
        except (ValueError, IntegrityError) as exc:
            return error(str(exc) if isinstance(exc, ValueError) else "A card identifier is already registered. Refresh inventory and retry.", status=400)
        order = fulfilment_orders(Order.objects.filter(pk=pk)).get()
        return success(order_fulfilment(order, review_group_id=serializer.validated_data.get("review_group_id")),
                       message="Cards assigned against order.")


@transaction.atomic
def assign_batch(order_id, data):
    # Serialize the whole batch before reading remaining entitlements. The
    # existing single-card path uses this same parent-order lock first.
    order = Order.objects.select_for_update().filter(pk=order_id).first()
    if order is None or not paid_orders().filter(pk=order_id).exists():
        raise ValueError("Choose an eligible order with successful payment evidence.")
    groups = item_recipient_groups(order)
    slots = {row.pk: (item, row) for item, rows, valid in groups if valid for row in rows}
    requested = data["cards"]
    ids = [row["recipient_id"] for row in requested]
    if review_group_id := data.get("review_group_id"):
        review_slots = {row.pk for group in review_groups_from_orders([order])
                        if group["anchor"].pk == review_group_id for row in group["members"]}
        if not review_slots.issuperset(ids):
            raise ValueError("Every recipient slot must belong to the selected Review group.")
    if len(ids) != len(set(ids)):
        raise ValueError("Each fulfilment slot may appear only once in a batch.")
    inventory_ids = [row["card_id"] for row in requested if "card_id" in row]
    if len(inventory_ids) != len(set(inventory_ids)):
        raise ValueError("A physical card may fulfil only one slot.")
    # Stable inventory lock order also covers overlapping multi-order batches.
    inventory = {card.pk: card for card in NfcCard.objects.select_for_update().filter(pk__in=inventory_ids).order_by("pk")}
    assigned = []
    for row in requested:
        if row["recipient_id"] not in slots:
            raise ValueError("The recipient does not belong to a valid purchased item in this order.")
        item, recipient = slots[row["recipient_id"]]
        if not recipient.user_id or (item.card_type in DIGITAL_CARD_TYPES and (
            not recipient.profile_id or recipient.profile.user_id != recipient.user_id
        )):
            raise ValueError("This recipient's existing account and profile must be ready before assignment.")
        if data.get("profile_id") is not None and recipient.profile_id != data["profile_id"]:
            raise ValueError("This recipient does not belong to the selected profile.")
        if "card_id" in row:
            card = inventory.get(row["card_id"])
            if card is None:
                raise ValueError("The selected inventory card no longer exists.")
        else:
            # Stable application identifiers make an identical retry a no-op,
            # including when the first successful response was lost. These
            # identifiers do not claim to be hardware chip UIDs.
            digest = hashlib.sha256(f'{data["request_id"]}:{recipient.pk}'.encode()).hexdigest().upper()
            fields = row["new_card"]
            allowed = {"uid", "serial_number", "color", "purchase_date", "notes"}
            if set(fields) - allowed:
                raise ValueError("Card type, recipient and status are determined by the purchased slot.")
            uid, serial = fields.get("uid"), fields.get("serial_number")
            uid = uid.strip() if isinstance(uid, str) else uid
            serial = serial.strip() if isinstance(serial, str) else serial
            candidate = {**fields, "uid": uid or f"04{digest[:20]}",
                         "serial_number": serial or f"SN{digest[:18]}",
                         "card_type": item.card_type}
            card = recipient.assigned_card
            # Only the *same* identifiers and metadata qualify as a retry.
            if card is not None:
                normalized = AdminCardWriteSerializer(data=candidate, existing_card=card)
                normalized.is_valid(raise_exception=True)
                if any(getattr(card, key) != value for key, value in normalized.validated_data.items()):
                    raise ValueError("This fulfilment slot already has a different physical card.")
            else:
                normalized = AdminCardWriteSerializer(data=candidate)
                normalized.is_valid(raise_exception=True)
                card = NfcCard.objects.create(**normalized.validated_data, status=NfcCard.Status.UNASSIGNED)
        assign_card_to_order(order, card, recipient_id=recipient.pk, on_assigned=assigned.append)
    queue_card_assignment_emails(*assigned)


class AdminCardProgrammingView(APIView):
    permission_classes = [IsAdminRole]

    @transaction.atomic
    def post(self, request, pk):
        # An explicit manual confirmation; never activates or ships anything.
        if type(request.data.get("confirmed")) is not bool:
            raise ValidationError({"confirmed": "Confirm whether the card was programmed and tested."})
        card = NfcCard.objects.select_for_update().filter(pk=pk).first()
        if card is None:
            return error("Card not found.", status=404)
        linked = OrderRecipient.objects.filter(assigned_card=card, user_id=card.user_id).exists() or Order.objects.filter(assigned_card=card, customer_id=card.user_id).exists()
        if not card.user_id or not linked:
            return error("Assign this physical card against an order first.", status=400)
        if request.data["confirmed"] and not card.programmed_at and card.card_type == NfcCard.CardType.REVIEW:
            programming_url = card.programming_url
            if not review_programming_ready(card, card_review_destination(card), programming_url):
                return error("The Review card must be assigned or active and have a configured destination and programming URL.", status=400)
            if not review_card_is_active(card):
                readback = request.data.get("readback_url")
                if not isinstance(readback, str) or readback.strip() != programming_url:
                    return error("Read the URL from this physical card in My NFC and enter it to confirm the test before activation.", status=400)
        card.programmed_at = (card.programmed_at or timezone.now()) if request.data["confirmed"] else None
        card.save(update_fields=["programmed_at", "updated_at"])
        return success(NfcCardAdminSerializer(card).data, message="Manual programming confirmation saved.")
