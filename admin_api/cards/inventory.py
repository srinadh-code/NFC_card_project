"""Derived inventory metadata and profile totals; no fulfilment writes."""
from django.db.models import Case, CharField, Count, F, IntegerField, OuterRef, Q, Subquery, Value, When
from django.db.models.functions import Cast, Coalesce, Concat

from common.card_products import DIGITAL_CARD_TYPES
from nfc_cards.models import NfcCard
from orders.models import Order, OrderRecipient
from profiles.models import Profile

CONFIGURATIONS = ("INDIVIDUAL", "SHARED", "EXISTING", "UNASSIGNED", "NOT_APPLICABLE", "LEGACY", "REVIEW_INDIVIDUAL", "REVIEW_SHARED")


def _configuration_slot():
    # A physical card has at most one recipient assignment. Check actual
    # ownership/profile relationships instead of matching display strings.
    return OrderRecipient.objects.filter(
        assigned_card_id=OuterRef("pk"), user_id=OuterRef("user_id"),
    ).filter(Q(card_type=OuterRef("card_type")) | Q(card_type="")).filter(
        Q(profile_id=OuterRef("user__profile__pk")) | Q(profile_id__isnull=True),
    ).order_by("pk")


def with_card_configuration(cards):
    """Annotate physical cards using the inventory's fulfilment metadata."""
    from nfc_cards.review_groups import review_groups

    review_cards = []
    review_slots = OrderRecipient.objects.filter(assigned_card_id__in=cards.filter(
        card_type=NfcCard.CardType.REVIEW,
    ).order_by().values("pk"))
    if review_slots.exists():
        for group in review_groups(order_ids=review_slots.order_by().values("order_id")):
            ids = [row.assigned_card_id for row in group["members"] if row.assigned_card_id and row.assigned_card.user_id == row.user_id]
            if ids:
                review_cards.append((group["anchor"].pk, group["anchor"].profile_configuration, ids))
    slot = _configuration_slot()
    return cards.annotate(
        _review_group_id=Case(*[When(pk__in=ids, then=Value(anchor)) for anchor, mode, ids in review_cards], default=None, output_field=IntegerField()),
        profile_id=Case(When(card_type__in=DIGITAL_CARD_TYPES, then=F("user__profile__pk")), default=None, output_field=IntegerField()),
    ).alias(
        _review_mode=Case(*[When(pk__in=ids, then=Value(mode)) for anchor, mode, ids in review_cards], default=None, output_field=CharField()),
        _purchase_configuration=Subquery(slot.values("profile_configuration")[:1]),
        _repeat_source=Subquery(slot.filter(order__replacement_for__isnull=True).values("repeat_source_id")[:1]),
    ).annotate(
        configuration=Case(
            When(user_id__isnull=True, then=Value("UNASSIGNED")),
            When(card_type="REVIEW", _review_mode="SHARED", then=Value("REVIEW_SHARED")),
            When(card_type="REVIEW", _review_mode="INDIVIDUAL", then=Value("REVIEW_INDIVIDUAL")),
            When(card_type=NfcCard.CardType.REVIEW, then=Value("NOT_APPLICABLE")),
            When(_repeat_source__isnull=False, then=Value("EXISTING")),
            When(_purchase_configuration="SHARED", then=Value("SHARED")),
            When(_purchase_configuration="INDIVIDUAL", then=Value("INDIVIDUAL")),
            default=Value("LEGACY"), output_field=CharField(),
        ),
    )


def inventory_queryset():
    cards = NfcCard.objects.select_related("user__profile").order_by("-created_at", "-pk")
    slot = _configuration_slot()
    historical = Order.objects.filter(assigned_card_id=OuterRef("pk"), customer_id=OuterRef("user_id"))
    return with_card_configuration(cards).annotate(
        replaces_card_id=Subquery(historical.values("replacement_for_id")[:1], output_field=IntegerField()),
        order_id=Coalesce(Subquery(slot.values("order_id")[:1]), Subquery(historical.values("pk")[:1]), output_field=IntegerField()),
        order_number=Coalesce(Subquery(slot.values("order__order_number")[:1]), Subquery(historical.values("order_number")[:1])),
        group_key=Case(
            When(_review_group_id__isnull=False, then=Concat(Value("review:"), Cast("_review_group_id", CharField()))),
            When(profile_id__isnull=False, then=Concat(Value("profile:"), Cast("profile_id", CharField()))),
            When(user_id__isnull=True, then=Value("unassigned")),
            When(card_type=NfcCard.CardType.REVIEW, then=Value("review")),
            default=Value("legacy"), output_field=CharField(),
        ),
    )


def inventory_summary(queryset):
    return queryset.aggregate(
        total=Count("pk"),
        active=Count("pk", filter=Q(status=NfcCard.Status.ACTIVE)),
        inactive=Count("pk", filter=Q(status=NfcCard.Status.INACTIVE)),
        lost=Count("pk", filter=Q(status=NfcCard.Status.LOST)),
        individual=Count("pk", filter=Q(configuration="INDIVIDUAL")),
        shared=Count("pk", filter=Q(configuration="SHARED")),
        existing=Count("pk", filter=Q(configuration="EXISTING")),
        review=Count("pk", filter=Q(card_type=NfcCard.CardType.REVIEW)),
        unassigned=Count("pk", filter=Q(configuration="UNASSIGNED")),
    )


def group_summaries(inventory, matching, keys):
    """Totals span the complete inventory, independently of card pagination."""
    keys = list(dict.fromkeys(keys))
    groups = {key: {"key": key, "profile_id": int(key.split(":")[1]) if key.startswith("profile:") else None,
                    "customer_name": None, "customer_email": None, "profile_url": None,
                    "total_cards": 0, "matching_cards": 0, "status_counts": {}, "matching_status_counts": {},
                    "configuration_counts": {}, "matching_configuration_counts": {}} for key in keys}
    for queryset, count_key, status_key, configuration_key in (
        (inventory, "total_cards", "status_counts", "configuration_counts"),
        (matching, "matching_cards", "matching_status_counts", "matching_configuration_counts"),
    ):
        rows = queryset.filter(group_key__in=keys).order_by().values("group_key", "configuration", "status").annotate(cards=Count("pk"))
        for row in rows:
            group = groups[row["group_key"]]
            group[count_key] += row["cards"]
            group[status_key][row["status"]] = group[status_key].get(row["status"], 0) + row["cards"]
            group[configuration_key][row["configuration"]] = group[configuration_key].get(row["configuration"], 0) + row["cards"]
    profile_ids = [group["profile_id"] for group in groups.values() if group["profile_id"] is not None]
    for profile in Profile.objects.filter(pk__in=profile_ids).select_related("user"):
        groups[f"profile:{profile.pk}"].update(customer_name=profile.user.full_name, customer_email=profile.user.email,
                                               profile_url=profile.public_url)
    review_ids = [int(key.split(":")[1]) for key in keys if key.startswith("review:")]
    for row in OrderRecipient.objects.filter(pk__in=review_ids).select_related("user"):
        groups[f"review:{row.pk}"].update(customer_name=row.review_business_name or row.name,
                                          customer_email=row.user.email if row.user_id else None)
    return [groups[key] for key in keys]
