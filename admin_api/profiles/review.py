"""Read-only admin view of paid Review allocations and legacy destinations."""
import re

from django.db.models import Q
from rest_framework.views import APIView

from admin_api.permissions import IsAdminRole
from common.pagination import StandardPagination
from common.response import error, success
from nfc_cards.fulfilment import card_details, fulfilment_orders, paid_orders, valid_assignment
from nfc_cards.models import NfcCard
from nfc_cards.review_groups import legacy_review_replacements, review_groups, review_groups_by_anchor, saved_review_destination


def group_summary(group_id, user, name, email, business, url, configuration, cards):
    destination = saved_review_destination(url)
    return {
        "id": group_id, "customer_name": user.full_name, "recipient_name": name, "recipient_email": email,
        "account_status": "Disabled" if not user.is_active else "Awaiting Activation" if user.recipient_activation_pending else "Active",
        "business_name": business, "destination": destination,
        "configuration": configuration, "assigned": len(cards),
        "programmed": sum(bool(card.programmed_at) for card in cards),
        "active": sum(card.status == NfcCard.Status.ACTIVE for card in cards),
    }


def allocation_summary(group, *, detail=False):
    anchor = group["anchor"]
    assigned = [row for row in group["members"] if valid_assignment(row, NfcCard.CardType.REVIEW)]
    purchased = len(group["members"])
    summary = group_summary(str(anchor.pk), anchor.user, anchor.name, anchor.email, anchor.review_business_name,
                            anchor.review_url, anchor.profile_configuration, [row.assigned_card for row in assigned])
    orders = {}
    for row in group["members"]:
        entry = orders.setdefault(row.order_id, {
            "id": row.order_id, "order_number": row.order.order_number, "recipient_id": row.pk, "assignable": False,
            "additional_cards": row.order_id != anchor.order_id and not row.order.replacement_for_id,
            "replaces_card_id": row.order.replacement_for_id,
        })
        if not entry["assignable"] and row.assigned_card_id is None:
            entry.update(recipient_id=row.pk, assignable=True)
    summary.update(purchased=purchased, remaining=purchased - len(assigned), orders=list(orders.values()))
    if detail:
        summary["cards"] = [card_details(row.assigned_card, order=row.order, recipient=row, review_anchor=anchor) for row in assigned]
    return summary


def legacy_summaries(user_id=None, *, detail=False):
    # The legacy workspace is the owner's existing Profile destination. Only
    # cards with no recipient relationship use it in the public resolver.
    replacements = legacy_review_replacements()
    cards = NfcCard.objects.filter(card_type=NfcCard.CardType.REVIEW, user__isnull=False).filter(
        Q(recipient_assignments__isnull=True) | Q(fulfils_order__in=replacements),
    ).select_related("user__profile").distinct()
    orders = paid_orders().filter(items__card_type=NfcCard.CardType.REVIEW).filter(
        Q(recipients__isnull=True) | Q(pk__in=replacements.values("pk")),
    ).select_related("customer__profile")
    if user_id is not None:
        cards = cards.filter(user_id=user_id)
        orders = orders.filter(customer_id=user_id)

    workspaces = {}
    for card in cards:
        workspace = workspaces.setdefault(card.user_id, {"user": card.user, "cards": [], "orders": []})
        workspace["cards"].append(card)
    for order in fulfilment_orders(orders.distinct()):
        items = list(order.items.all())
        if len(items) == 1 and items[0].qty == 1 and items[0].card_type == NfcCard.CardType.REVIEW:
            workspace = workspaces.setdefault(order.customer_id, {"user": order.customer, "cards": [], "orders": []})
            workspace["orders"].append(order)

    for workspace in workspaces.values():
        user, cards, orders = workspace["user"], workspace["cards"], workspace["orders"]
        profile = getattr(user, "profile", None)
        orders_by_card = {order.assigned_card_id: order for order in orders if order.assigned_card_id}
        tracked = sum(card.pk in orders_by_card for card in cards)
        summary = group_summary(f"legacy:{user.pk}", user, user.full_name, user.email,
                                profile.google_review_business_name if profile else "",
                                profile.google_review_url if profile else "", "LEGACY", cards)
        summary.update(purchased=len(orders) if orders and tracked == len(cards) else None,
                       remaining=len(orders) - tracked if orders else None,
                       orders=[{"id": order.pk, "order_number": order.order_number, "recipient_id": None,
                                "replaces_card_id": order.replacement_for_id,
                                "assignable": order.assigned_card_id is None} for order in orders])
        if detail:
            summary["cards"] = [card_details(card, order=orders_by_card.get(card.pk)) for card in cards]
        yield summary


class AdminReviewGroupListView(APIView):
    permission_classes = [IsAdminRole]

    def get(self, request):
        search = request.query_params.get("search", "").strip().casefold().removeprefix("#")
        groups = [allocation_summary(group) for group in review_groups_by_anchor(review_groups()).values()]
        groups.extend(legacy_summaries())
        if search:
            groups = [group for group in groups if any(search in value.casefold() for value in (
                group["id"], group["business_name"], group["recipient_name"], group["recipient_email"], group["customer_name"],
                *(value for order in group["orders"] for value in (str(order["id"]), order["order_number"])),
            ))]
        paginator = StandardPagination()
        page = paginator.paginate_queryset(groups, request)
        return paginator.get_paginated_response(page)


class AdminReviewGroupDetailView(APIView):
    permission_classes = [IsAdminRole]

    def get(self, request, group_id):
        if not re.fullmatch(r"(?:legacy:)?[1-9][0-9]{0,18}", group_id):
            return error("Review group not found.", status=404)
        if group_id.startswith("legacy:"):
            group = next(legacy_summaries(int(group_id.split(":")[1]), detail=True), None)
        else:
            anchor_id = int(group_id)
            allocation = review_groups_by_anchor(review_groups(anchor_id=anchor_id)).get(anchor_id)
            group = allocation_summary(allocation, detail=True) if allocation else None
        return success(group) if group else error("Review group not found.", status=404)
