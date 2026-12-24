# Admin-facing NFC card serializers. Operate on nfc_cards.models.NfcCard —
# the domain app stays the single source of truth for the model; this
# package only owns the admin read/write *shapes* around it.
import secrets
import re

from rest_framework import serializers

from accounts.models import User
from nfc_cards.assignment import assignment_accounts
from nfc_cards.models import NfcCard


class NfcCardAdminSerializer(serializers.ModelSerializer):
    """Read/output representation for the admin card inventory screen."""

    customer_id = serializers.IntegerField(source="user_id", read_only=True)
    customer_name = serializers.SerializerMethodField()
    customer_email = serializers.SerializerMethodField()
    programming_url = serializers.ReadOnlyField()
    profile_id = serializers.IntegerField(read_only=True, allow_null=True)
    configuration = serializers.CharField(read_only=True)
    group_key = serializers.CharField(read_only=True)
    order_id = serializers.IntegerField(read_only=True, allow_null=True)
    order_number = serializers.CharField(read_only=True, allow_null=True)
    replaces_card_id = serializers.IntegerField(read_only=True, allow_null=True)

    class Meta:
        model = NfcCard
        fields = [
            "id",
            "uid",
            "serial_number",
            "card_type",
            "color",
            "status",
            "customer_id",
            "customer_name",
            "customer_email",
            "assigned_on",
            "activated_on",
            "purchase_date",
            "notes",
            "programming_url",
            "programmed_at",
            "profile_id", "configuration", "group_key", "order_id", "order_number", "replaces_card_id",
        ]
        read_only_fields = fields

    def to_representation(self, instance):
        # List views annotate in one query; individual write responses use
        # the same metadata calculation for the single changed card.
        if not hasattr(instance, "configuration"):
            from .inventory import inventory_queryset
            instance = inventory_queryset().get(pk=instance.pk)
        return super().to_representation(instance)

    def get_customer_name(self, obj):
        return obj.user.full_name if obj.user_id else None

    def get_customer_email(self, obj):
        return obj.user.email if obj.user_id else None


def generate_uid():
    candidate = f"04{secrets.token_hex(4).upper()}"
    while NfcCard.objects.filter(uid=candidate).exists():
        candidate = f"04{secrets.token_hex(4).upper()}"
    return candidate


class AdminCardWriteSerializer(serializers.Serializer):
    """Shared validation for admin create/edit — a plain Serializer (not a
    ModelSerializer) so blank uid/serial_number can be auto-generated before
    the uniqueness check runs, and so `customer_email` (not a model field)
    can be resolved to a user in the view."""

    uid = serializers.CharField(max_length=32, required=False, allow_blank=True)
    serial_number = serializers.CharField(max_length=20, required=False, allow_blank=True)
    card_type = serializers.ChoiceField(choices=NfcCard.CardType.choices, required=False)
    color = serializers.CharField(max_length=30, required=False)
    status = serializers.ChoiceField(choices=NfcCard.Status.choices, required=False)
    purchase_date = serializers.DateField(required=False, allow_null=True)
    notes = serializers.CharField(required=False, allow_blank=True)
    customer_email = serializers.EmailField(required=False, allow_blank=True)
    recipient_id = serializers.IntegerField(required=False, min_value=1)

    def __init__(self, *args, existing_card=None, **kwargs):
        self._existing_card = existing_card
        super().__init__(*args, **kwargs)

    def validate_uid(self, value):
        value = value.strip()
        if not value:
            return value
        qs = NfcCard.objects.filter(uid__iexact=value)
        if self._existing_card:
            qs = qs.exclude(pk=self._existing_card.pk)
        if qs.exists():
            raise serializers.ValidationError("A card with this UID is already registered.")
        return value

    def validate(self, attrs):
        card_type = attrs.get("card_type", self._existing_card.card_type if self._existing_card else NfcCard.CardType.CUSTOM)
        uid = attrs.get("uid", self._existing_card.uid if self._existing_card else "")
        # New Review links encode this UID as one stable path segment.
        # Digital inventory retains its established UID validation behavior.
        if card_type == NfcCard.CardType.REVIEW and uid and not re.fullmatch(r"[A-Za-z0-9_-]{1,32}", uid):
            raise serializers.ValidationError({"uid": "Use letters, numbers, hyphens or underscores for a Google Review UID."})
        return attrs

    def validate_serial_number(self, value):
        value = value.strip()
        if not value:
            return value
        qs = NfcCard.objects.filter(serial_number__iexact=value)
        if self._existing_card:
            qs = qs.exclude(pk=self._existing_card.pk)
        if qs.exists():
            raise serializers.ValidationError("A card with this serial number is already registered.")
        return value

    def validate_customer_email(self, value):
        value = value.strip().lower()
        if not value:
            return value
        customer = assignment_accounts(value).filter(role=User.Role.CUSTOMER).first()
        if customer is None:
            raise serializers.ValidationError("No customer account found with that email.")
        return value


class AdminCardAssignSerializer(serializers.Serializer):
    email = serializers.EmailField()
    recipient_id = serializers.IntegerField(required=False, min_value=1)

    def validate_email(self, value):
        value = value.strip().lower()
        customer = assignment_accounts(value).filter(role=User.Role.CUSTOMER).first()
        if customer is None:
            raise serializers.ValidationError("No customer account found with that email.")
        return value
