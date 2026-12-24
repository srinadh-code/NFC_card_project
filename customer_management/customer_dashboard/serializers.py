from rest_framework import serializers

from customer_management.customer_analytics.serializers import AnalyticsEventSerializer
from customer_management.customer_notifications.serializers import NotificationSerializer
from nfc_cards.serializers import CustomerNfcCardSerializer


class DashboardTotalsSerializer(serializers.Serializer):
    profile_views = serializers.IntegerField()
    nfc_taps = serializers.IntegerField()
    qr_scans = serializers.IntegerField()
    review_taps = serializers.IntegerField()
    review_qr_scans = serializers.IntegerField()
    leads = serializers.IntegerField()
    orders = serializers.IntegerField()


class CardCountsSerializer(serializers.Serializer):
    total = serializers.IntegerField()
    active = serializers.IntegerField()
    inactive = serializers.IntegerField()
    lost = serializers.IntegerField()
    awaiting_activation = serializers.IntegerField()


class ProductCardCountsSerializer(CardCountsSerializer):
    purchased = serializers.IntegerField()
    pending_assignment = serializers.IntegerField()


class DashboardCardCountsSerializer(CardCountsSerializer):
    review_destinations = serializers.IntegerField()
    digital = ProductCardCountsSerializer()
    review = ProductCardCountsSerializer()


class CustomerDashboardSerializer(serializers.Serializer):
    totals = DashboardTotalsSerializer()
    nfc_cards = CustomerNfcCardSerializer(many=True)
    card_counts = DashboardCardCountsSerializer()
    recent_notifications = NotificationSerializer(many=True)
    recent_activity = AnalyticsEventSerializer(many=True)
