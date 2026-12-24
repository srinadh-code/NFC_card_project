from customer_management.customer_analytics.models import AnalyticsEvent
from customer_management.customer_analytics.services import summary as analytics_summary
from customer_management.customer_leads.models import Lead
from customer_management.customer_notifications.models import Notification
from customer_management.customer_notifications.services import sync_due_customer_announcements
from nfc_cards.customer_cards import customer_inventory
from nfc_cards.review_groups import review_card_events, review_event_totals
# Not customer_management.customer_orders.Order — that table is no longer
# where checkout writes orders (see config/urls.py's routing comment). The
# live Order model is `orders.Order`, keyed by `customer` not `user`.
from orders.models import Order


def get_dashboard(user):
    # Cheap no-op unless a scheduled customer announcement just became due
    # — see customer_notifications.services for why this has to be called
    # on read rather than by a background task.
    sync_due_customer_announcements()
    totals = analytics_summary(user)["totals"]
    cards, card_details, card_counts = customer_inventory(user)
    review_totals = review_event_totals(list(review_card_events(user, [card for card in cards if card.card_type == "REVIEW"]).values()))

    return {
        "totals": {
            "profile_views": totals["profile_views"],
            "nfc_taps": totals["nfc_taps"],
            "qr_scans": totals["qr_scans"],
            "review_taps": review_totals["taps"],
            "review_qr_scans": review_totals["qr_scans"],
            "leads": Lead.objects.filter(user=user).count(),
            "orders": Order.objects.filter(customer=user).count(),
        },
        "nfc_cards": cards,
        "card_details": card_details,
        "card_counts": card_counts,
        "recent_notifications": Notification.objects.filter(user=user)[:5],
        "recent_activity": AnalyticsEvent.objects.filter(user=user)[:10],
    }
