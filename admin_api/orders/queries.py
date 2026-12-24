from django.db.models import Case, CharField, Count, Exists, F, Min, OuterRef, Prefetch, Q, Subquery, TextChoices, Value, When
from django.db.models.functions import Coalesce

from common.card_products import DIGITAL_CARD_TYPES, REVIEW_CARD_TYPE
from orders.models import Order, OrderItem, OrderRecipient


class PurchaseConfiguration(TextChoices):
    INDIVIDUAL_PROFILE = "INDIVIDUAL_PROFILE"
    SHARED_PROFILE = "SHARED_PROFILE"
    EXISTING_PROFILE = "EXISTING_PROFILE"
    INDIVIDUAL_REVIEW = "INDIVIDUAL_REVIEW"
    SHARED_REVIEW = "SHARED_REVIEW"
    EXISTING_REVIEW = "EXISTING_REVIEW"
    MIXED = "MIXED"
    LEGACY = "LEGACY"


def _item_configuration():
    config = PurchaseConfiguration
    # Historical items were backfilled with INDIVIDUAL. A recipient snapshot
    # establishes that the order has recorded card allocations.
    has_recipients = Exists(OrderRecipient.objects.filter(order_id=OuterRef("order_id")))
    return Case(
        When(card_type__in=DIGITAL_CARD_TYPES, repeat_source_id__isnull=False, order__replacement_for__isnull=True, then=Value(config.EXISTING_PROFILE)),
        When(card_type__in=DIGITAL_CARD_TYPES, profile_configuration="SHARED", then=Value(config.SHARED_PROFILE)),
        When(card_type=REVIEW_CARD_TYPE, repeat_source_id__isnull=False, order__replacement_for__isnull=True, then=Value(config.EXISTING_REVIEW)),
        When(card_type=REVIEW_CARD_TYPE, profile_configuration="SHARED", then=Value(config.SHARED_REVIEW)),
        When(Q(profile_configuration="INDIVIDUAL") & has_recipients, then=Case(
            When(card_type__in=DIGITAL_CARD_TYPES, then=Value(config.INDIVIDUAL_PROFILE)),
            When(card_type=REVIEW_CARD_TYPE, then=Value(config.INDIVIDUAL_REVIEW)),
            output_field=CharField(),
        )),
        output_field=CharField(),
    )


def admin_order_queryset():
    items = OrderItem.objects.alias(configuration=_item_configuration())
    summary = items.filter(order_id=OuterRef("pk")).order_by().values("order_id").annotate(
        distinct_configurations=Count("configuration", distinct=True),
        configured_items=Count("configuration"),
        total_items=Count("pk"),
    ).annotate(order_configuration=Case(
        When(distinct_configurations__gt=1, then=Value(PurchaseConfiguration.MIXED)),
        When(configured_items=F("total_items"), then=Min("configuration")),
        default=Value(PurchaseConfiguration.LEGACY),
    )).values("order_configuration")
    item_rows = items.select_related("repeat_source__order").annotate(
        purchase_configuration=Coalesce(F("configuration"), Value(PurchaseConfiguration.LEGACY)),
    )
    recipient_rows = OrderRecipient.objects.select_related(
        "user__onboarding", "profile", "assigned_card", "repeat_source__order",
    )
    return Order.objects.select_related("customer__onboarding", "checkout_session", "replacement_for").annotate(
        purchase_configuration=Coalesce(Subquery(summary), Value(PurchaseConfiguration.LEGACY)),
    ).prefetch_related(Prefetch("items", queryset=item_rows), Prefetch("recipients", queryset=recipient_rows)).order_by("-placed_at", "-pk")
