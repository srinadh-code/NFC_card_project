from collections import Counter

from rest_framework import serializers

from accounts.models import User
from nfc_cards.models import NfcCard
from nfc_cards.serializers import NfcCardMiniSerializer
from orders.models import Order


class OrderMiniSerializer(serializers.ModelSerializer):
    total = serializers.DecimalField(max_digits=10, decimal_places=2, read_only=True)

    class Meta:
        model = Order
        fields = ["id", "status", "payment_status", "total", "placed_at"]
        read_only_fields = fields


class AdminCustomerListSerializer(serializers.ModelSerializer):
    """One row per customer account with optional digital profile details."""

    name = serializers.CharField(source="full_name", read_only=True)
    company = serializers.CharField(source="digital_profile.company", read_only=True, default="")
    designation = serializers.CharField(source="digital_profile.designation", read_only=True, default="")
    username = serializers.CharField(source="digital_profile.username", read_only=True, default="")
    avatar = serializers.SerializerMethodField()
    status = serializers.SerializerMethodField()
    joined_on = serializers.DateTimeField(source="created_at", read_only=True)
    card_count = serializers.SerializerMethodField()
    order_count = serializers.SerializerMethodField()
    recipient_allocation_count = serializers.SerializerMethodField()
    activated_card_count = serializers.SerializerMethodField()
    assigned_card_breakdown = serializers.SerializerMethodField()
    profile_status = serializers.CharField(source="digital_profile.status", read_only=True, default=None)
    activation_status = serializers.SerializerMethodField()
    profile_url = serializers.ReadOnlyField(source="digital_profile.public_url", default=None)

    class Meta:
        model = User
        fields = [
            "id",
            "name",
            "email",
            "phone",
            "company",
            "designation",
            "username",
            "status",
            "avatar",
            "joined_on",
            "card_count",
            "order_count",
            "recipient_allocation_count",
            "activated_card_count",
            "assigned_card_breakdown",
            "profile_status",
            "activation_status",
            "profile_url",
        ]
        read_only_fields = fields

    def get_avatar(self, obj):
        profile = obj.digital_profile
        return profile.avatar.url if profile and profile.avatar else obj.avatar_url

    def get_status(self, obj):
        return "Active" if obj.is_active else "Inactive"

    def get_card_count(self, obj):
        return obj.nfc_cards.count()

    def get_order_count(self, obj):
        return obj.orders.count()

    def get_recipient_allocation_count(self, obj):
        return len(obj.paid_allocations)

    def get_activated_card_count(self, obj):
        return sum(card.status == NfcCard.Status.ACTIVE for card in obj.nfc_cards.all())

    def get_assigned_card_breakdown(self, obj):
        digital = Counter()
        review = Counter()
        profile_ids = set()
        review_group_ids = set()
        for card in obj.nfc_cards.all():
            if card.card_type == NfcCard.CardType.REVIEW:
                configuration = "LEGACY" if card.configuration == "NOT_APPLICABLE" else card.configuration
                review[configuration] += 1
                if card._review_group_id is not None:
                    review_group_ids.add(str(card._review_group_id))
                elif not card.has_recipient_assignment:
                    review_group_ids.add(f"legacy:{obj.pk}")
            else:
                digital[card.configuration] += 1
                if card.profile_id is not None:
                    profile_ids.add(card.profile_id)

        return {
            "digital_profile": {"total": digital.total(), "configurations": dict(digital), "profile_ids": sorted(profile_ids)},
            "google_review": {"total": review.total(), "configurations": dict(review), "review_group_ids": sorted(review_group_ids)},
        }

    def get_activation_status(self, obj):
        return "PENDING" if obj.recipient_activation_pending else "ACTIVATED"


class AdminCustomerDetailSerializer(AdminCustomerListSerializer):
    """Adds full profile detail, social links, the customer's real NFC
    cards, and order/transaction summaries on top of the list row shape."""

    website = serializers.URLField(source="digital_profile.website", read_only=True, default="")
    address = serializers.CharField(source="digital_profile.address", read_only=True, default="")
    bio = serializers.CharField(source="digital_profile.bio", read_only=True, default="")
    social_links = serializers.SerializerMethodField()
    cards = serializers.SerializerMethodField()
    total_spent = serializers.SerializerMethodField()
    recent_orders = serializers.SerializerMethodField()
    transaction_summary = serializers.SerializerMethodField()
    recipient_allocations = serializers.SerializerMethodField()

    class Meta(AdminCustomerListSerializer.Meta):
        fields = AdminCustomerListSerializer.Meta.fields + [
            "website",
            "address",
            "bio",
            "social_links",
            "cards",
            "total_spent",
            "recent_orders",
            "transaction_summary",
            "recipient_allocations",
        ]
        read_only_fields = fields

    def get_recipient_allocations(self, obj):
        from admin_api.orders.serializers import OrderRecipientSerializer

        return OrderRecipientSerializer(obj.paid_allocations, many=True).data

    def get_social_links(self, obj):
        from profiles.serializers import SocialLinkSerializer

        links = obj.digital_profile.social_links.all() if obj.digital_profile else []
        return SocialLinkSerializer(links, many=True).data

    def get_cards(self, obj):
        return NfcCardMiniSerializer(obj.nfc_cards.all(), many=True).data

    def get_total_spent(self, obj):
        orders = obj.orders.exclude(status=Order.Status.CANCELLED)
        return sum((o.total for o in orders), start=0)

    def get_recent_orders(self, obj):
        orders = obj.orders.all()[:5]
        return OrderMiniSerializer(orders, many=True).data

    def get_transaction_summary(self, obj):
        from orders.models import Transaction

        transactions = Transaction.objects.filter(order__customer=obj)
        paid = transactions.filter(status=Order.PaymentStatus.PAID)
        refunded = transactions.filter(status=Order.PaymentStatus.REFUNDED)
        return {
            "count": transactions.count(),
            "total_paid": sum((t.amount for t in paid), start=0),
            "total_refunded": sum((t.amount for t in refunded), start=0),
        }
