from django.db import transaction
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.views.decorators.cache import never_cache
from rest_framework.permissions import AllowAny
from rest_framework.views import APIView

from analytics.models import TapEvent
from analytics.tracking import log_event
from common.permissions import IsRecipientCustomer
from common.response import error, success

from .models import NfcCard, review_uid_from_identifier
from .assignment import assignment_recipient, ensure_card_assignment_available, is_replacement_card, needs_replacement_programming
from .customer_cards import customer_inventory
from .serializers import (
    ActivateCardSerializer,
    CustomerNfcCardSerializer,
    DeactivateCardSerializer,
    NfcCardSerializer,
    TrackEventSerializer,
)


class MyCardsView(APIView):
    permission_classes = [IsRecipientCustomer]

    def get(self, request):
        cards, details, _ = customer_inventory(request.user)
        return success(CustomerNfcCardSerializer(cards, many=True, context={"card_details": details}).data)


class MarkLostCardView(APIView):
    permission_classes = [IsRecipientCustomer]

    @transaction.atomic
    def post(self, request, pk):
        from orders.models import lock_sqlite_order_writes

        lock_sqlite_order_writes()
        card = NfcCard.objects.select_for_update().filter(pk=pk, user=request.user).first()
        if card is None:
            return error("Card not found.", status=404)
        if card.status not in (NfcCard.Status.ACTIVE, NfcCard.Status.ASSIGNED, NfcCard.Status.INACTIVE, NfcCard.Status.LOST):
            return error("This card cannot be reported lost.", status=409)
        if card.status != NfcCard.Status.LOST:
            card.status = NfcCard.Status.LOST
            card.save(update_fields=["status", "updated_at"])
        return success(NfcCardSerializer(card).data, message="Card reported lost. NFC access is blocked.")


class ActivateCardView(APIView):
    """Customer claims a physical card by entering/scanning its UID."""

    permission_classes = [IsRecipientCustomer]

    @transaction.atomic
    def post(self, request):
        serializer = ActivateCardSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        uid = serializer.validated_data["uid"].strip()

        card = NfcCard.objects.filter(uid__iexact=uid).first()
        if card is None:
            return error("No card found with that ID.", status=404)

        # Paid assignment locks order before inventory. Do not first lock
        # the card here and invert that order against an admin assignment.
        if card.user_id is None and card.card_type == NfcCard.CardType.REVIEW:
            from admin_api.orders.services import assign_card_to_order
            try:
                recipient = assignment_recipient(request.user, card.card_type, allow_replacement=False)
                assign_card_to_order(recipient.order, card, recipient_id=recipient.pk)
            except ValueError as exc:
                return error(str(exc), status=400)
        card = NfcCard.objects.select_for_update().get(pk=card.pk)

        if card.user_id is not None and card.user_id != request.user.id:
            return error("This card is already claimed by another account.", status=400)

        if card.status == NfcCard.Status.BLOCKED:
            return error("This card has been blocked. Contact support.", status=400)
        if card.status == NfcCard.Status.LOST:
            return error("This card was reported lost. Contact support.", status=400)
        if card.status != NfcCard.Status.ACTIVE and needs_replacement_programming(card):
            return error("This replacement card is awaiting programming confirmation.", status=409)

        try:
            ensure_card_assignment_available(request.user, card=card)
        except ValueError as exc:
            return error(str(exc), status=400)

        now = timezone.now()
        card.user = request.user
        card.status = NfcCard.Status.ACTIVE
        if not card.assigned_on:
            card.assigned_on = now
        card.activated_on = card.activated_on or now
        card.save(update_fields=["user", "status", "assigned_on", "activated_on", "updated_at"])

        return success(NfcCardSerializer(card).data, message="Card activated.")


class ActivateAssignedCardView(APIView):
    """Activate or reactivate an existing assignment to this customer."""

    permission_classes = [IsRecipientCustomer]

    @transaction.atomic
    def post(self, request, pk):
        card = NfcCard.objects.select_for_update().filter(pk=pk).first()
        if card is None:
            return error("Card not found.", status=404)
        if card.user_id != request.user.id:
            return error("This card is not assigned to your account.", status=403)
        if card.status not in (NfcCard.Status.ASSIGNED, NfcCard.Status.INACTIVE):
            return error("This card is not in an assignable state.", status=400)
        if needs_replacement_programming(card):
            return error("This replacement card is awaiting programming confirmation.", status=409)

        card.status = NfcCard.Status.ACTIVE
        card.activated_on = card.activated_on or timezone.now()
        card.save(update_fields=["status", "activated_on", "updated_at"])

        return success(NfcCardSerializer(card).data, message="Card activated.")


class DeactivateCardView(APIView):
    """Customer takes their own card out of service (lets them re-activate later)."""

    permission_classes = [IsRecipientCustomer]

    @transaction.atomic
    def post(self, request):
        serializer = DeactivateCardSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        uid = serializer.validated_data["uid"].strip()

        card = NfcCard.objects.select_for_update().filter(uid__iexact=uid).first()
        if card is None:
            return error("No card found with that ID.", status=404)

        if card.user_id != request.user.id:
            return error("This card is not linked to your account.", status=403)

        if card.status not in (NfcCard.Status.ACTIVE, NfcCard.Status.ASSIGNED):
            return error("This card is not currently active.", status=400)
        if card.status == NfcCard.Status.ASSIGNED and is_replacement_card(card):
            return error("Activate this replacement card before deactivating it.", status=409)

        card.status = NfcCard.Status.INACTIVE
        card.save(update_fields=["status", "updated_at"])

        return success(NfcCardSerializer(card).data, message="Card deactivated.")


class CardResolveView(APIView):
    """
    Resolve an NFC tap or QR scan to its public destination without account data.

    Optional `?source=qr` distinguishes a QR-code scan from a plain NFC tap
    for analytics — a caller that omits it is assumed to be a direct NFC
    tap, since that's this endpoint's primary trigger.
    """

    permission_classes = [AllowAny]
    authentication_classes = []

    @method_decorator(never_cache)
    def get(self, request, identifier):
        if len(identifier) > 32:
            # Signed Review identifiers exceed the UID field's maximum
            # length. Failed verification must not fall back to UID/PK lookup.
            uid = review_uid_from_identifier(identifier)
            card = NfcCard.objects.filter(uid=uid, card_type=NfcCard.CardType.REVIEW).first() if uid else None
        else:
            # Preserve existing Digital and already-programmed raw UID URLs.
            card = NfcCard.objects.filter(uid__iexact=identifier).first()
            if card is None and identifier.isdigit():
                card = NfcCard.objects.filter(pk=int(identifier)).first()

        if card is not None and card.card_type == NfcCard.CardType.REVIEW:
            from .review import resolve_review_card
            return resolve_review_card(request, card)

        if card is None or card.status not in (NfcCard.Status.ACTIVE, NfcCard.Status.ASSIGNED):
            return error("This card is not active.", status=404)
        if card.status == NfcCard.Status.ASSIGNED and is_replacement_card(card):
            return error("This card is not active.", status=404)

        profile = getattr(card.user, "profile", None) if card.user_id else None
        if profile is None or not profile.profile_public:
            return error("This card's profile is not available.", status=404)

        action = TapEvent.Action.QR_SCAN if request.query_params.get("source") == "qr" else TapEvent.Action.TAP
        log_event(request, action=action, card=card, customer=card.user)

        from customer_management.customer_analytics.models import AnalyticsEvent
        from customer_management.customer_analytics.services import record_event

        record_event(card.user, AnalyticsEvent.EventType.NFC_TAP, request=request, source="nfc")

        return success({"redirect_url": profile.public_url_path})


class TrackEventView(APIView):
    """Public engagement tracking for actions that happen entirely
    client-side after a card has already resolved (saving the contact,
    sharing the profile) — see analytics.tracking.log_event."""

    permission_classes = [AllowAny]

    @transaction.atomic
    def post(self, request):
        serializer = TrackEventSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        card = NfcCard.objects.filter(uid__iexact=data["uid"]).first()
        if card is None or card.status == NfcCard.Status.LOST:
            return error("No card found with that ID.", status=404)

        action_map = {
            "contact_saved": TapEvent.Action.CONTACT_SAVED,
            "shared": TapEvent.Action.SHARED,
        }
        log_event(request, action=action_map[data["action"]], card=card, customer=card.user)
        return success(message="Recorded.")
