from uuid import uuid4

from django.test import override_settings
from django.urls import reverse
from rest_framework import status

from analytics.models import TapEvent
from common.test_utils import AuthenticatedAPITestCase, make_user
from customer_management.customer_analytics.models import AnalyticsEvent
from customer_management.customer_analytics.services import record_event
from customer_management.customer_leads.models import Lead
from customer_management.customer_notifications.models import Notification
from nfc_cards.models import NfcCard
from orders.models import Order, OrderItem, OrderRecipient, Transaction


def paid_card_slots(buyer, recipient, card_type, statuses, *, business="", destination="",
                    shared=False, repeat_source=None):
    order = Order.objects.create(customer=buyer, amount=500 * len(statuses), payment_status="PAID", payment_method="DUMMY")
    configuration = "SHARED" if shared or repeat_source else "INDIVIDUAL"
    item = OrderItem.objects.create(
        order=order, product_id=f"TEST-{card_type}", card_type=card_type, name=business or "NFC Profile Card",
        color="Black", profile_configuration=configuration, repeat_source=repeat_source, qty=len(statuses), price=500,
    )
    Transaction.objects.create(order=order, amount=order.amount, status="PAID", method=order.payment_method)
    rows = []
    for index, card_status in enumerate(statuses):
        reference = uuid4().hex[:8].upper()
        card = NfcCard.objects.create(
            user=recipient, card_type=card_type, status=card_status, uid=f"{card_type}-{reference}", serial_number=reference,
        ) if card_status else None
        rows.append(OrderRecipient.objects.create(
            order=order, user=recipient, card_type=card_type, name=recipient.full_name, email=recipient.email,
            assigned_card=card, profile_configuration=item.profile_configuration,
            repeat_source=repeat_source, shared_group="0" if configuration == "SHARED" else "",
            review_business_name=business if index == 0 else "", review_url=destination if index == 0 else "",
        ))
    return rows


class CustomerDashboardViewTests(AuthenticatedAPITestCase):
    def test_aggregates_totals_from_every_module(self):
        record_event(self.user, AnalyticsEvent.EventType.PROFILE_VIEW)
        record_event(self.user, AnalyticsEvent.EventType.NFC_TAP)
        record_event(self.user, AnalyticsEvent.EventType.QR_SCAN)
        Lead.objects.create(user=self.user, name="Lead One", email="lead@example.com")

        Order.objects.create(
            customer=self.user,
            amount=100,
            payment_method=Order.PaymentMethod.COD,
            shipping_line1="Addr",
            shipping_city="City",
            shipping_state="State",
            shipping_pincode="000000",
        )
        NfcCard.objects.create(
            uid="04AABBCC0099",
            serial_number=NfcCard.generate_serial_number(),
            status=NfcCard.Status.ACTIVE,
            user=self.user,
        )
        Notification.objects.create(user=self.user, title="Welcome")

        # Noise from another user — must never leak into these totals.
        record_event(self.other_user, AnalyticsEvent.EventType.PROFILE_VIEW)

        response = self.client.get(reverse("customer-dashboard"))

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        data = response.data["data"]
        self.assertEqual(data["totals"]["profile_views"], 1)
        self.assertEqual(data["totals"]["nfc_taps"], 1)
        self.assertEqual(data["totals"]["qr_scans"], 1)
        self.assertEqual(data["totals"]["leads"], 1)
        self.assertEqual(data["totals"]["orders"], 1)
        self.assertEqual(len(data["nfc_cards"]), 1)
        self.assertGreaterEqual(len(data["recent_notifications"]), 1)
        self.assertGreaterEqual(len(data["recent_activity"]), 3)

    def test_requires_authentication(self):
        self.client.force_authenticate(user=None)
        response = self.client.get(reverse("customer-dashboard"))
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    @override_settings(PUBLIC_NFC_BASE_URL="https://cards.example.com")
    def test_customer_inventory_groups_actions_and_dashboard_use_paid_owner_relationships(self):
        destination = "https://www.google.com/maps?cid=101"
        original, = paid_card_slots(self.user, self.user, "REVIEW", ["ACTIVE"], business="Original Store", destination=destination)
        additional, = paid_card_slots(self.user, self.user, "REVIEW", ["INACTIVE"], repeat_source=original)
        independent, = paid_card_slots(self.user, self.user, "REVIEW", ["BLOCKED"], business="Independent Store", destination=destination)
        shared, linked, waiting = paid_card_slots(
            self.user, self.user, "REVIEW", ["ASSIGNED", "ACTIVE", None], business="Shared Store", destination=destination, shared=True,
        )
        profiles = paid_card_slots(self.user, self.user, "CUSTOM", ["ACTIVE", "INACTIVE"])
        foreign, = paid_card_slots(self.user, self.other_user, "REVIEW", ["ACTIVE"], business="Gift", destination=destination)
        review_card = original.assigned_card
        TapEvent.objects.create(card=review_card, customer=self.user, action=TapEvent.Action.REVIEW_TAP)
        TapEvent.objects.create(card=shared.assigned_card, customer=self.user, action=TapEvent.Action.REVIEW_QR_SCAN)
        TapEvent.objects.create(card=foreign.assigned_card, customer=self.other_user, action=TapEvent.Action.REVIEW_TAP)

        owned = self.client.get(reverse("nfc-my-card")).data["data"]
        self.assertEqual(len(owned), len({card["id"] for card in owned}))
        self.assertEqual({card["id"] for card in owned}, {
            row.assigned_card_id for row in [original, additional, independent, shared, linked, *profiles]
        })
        added = next(card for card in owned if card["id"] == additional.assigned_card_id)
        self.assertEqual((added["configuration"], added["order_number"], added["review_group_id"]),
                         ("EXISTING", additional.order.order_number, str(original.pk)))

        dashboard = self.client.get(reverse("customer-dashboard")).data["data"]
        counts = dashboard["card_counts"]
        self.assertEqual((counts["total"], counts["active"], counts["inactive"], counts["review_destinations"]), (7, 3, 2, 3))
        self.assertEqual(counts["review"], {"total": 5, "active": 2, "inactive": 1, "lost": 0, "awaiting_activation": 1,
                                           "purchased": 6, "pending_assignment": 1})
        self.assertEqual((dashboard["totals"]["review_taps"], dashboard["totals"]["review_qr_scans"]), (1, 1))

        response = self.client.get(reverse("customer-google-review"))
        groups = {group["id"]: group for group in response.data["data"]["destinations"]}
        self.assertEqual(set(groups), {str(original.pk), str(shared.pk), str(independent.pk)})
        self.assertEqual({card["id"] for card in groups[str(original.pk)]["cards"]}, {review_card.pk, additional.assigned_card_id})
        self.assertEqual(groups[str(shared.pk)]["counts"]["total"], 2)
        self.assertEqual(groups[str(shared.pk)]["total_cards"], 3)
        self.assertEqual(groups[str(original.pk)]["stats"]["taps"], 1)
        self.assertEqual(groups[str(shared.pk)]["stats"]["qr_scans"], 1)
        self.assertIsNone(waiting.assigned_card_id)

        activation = reverse("nfc-cards-activate-assigned", args=[shared.assigned_card_id])
        self.assertEqual(self.client.post(activation).status_code, 200)
        self.assertEqual(self.client.post(reverse("nfc-deactivate"), {"uid": linked.assigned_card.uid}, format="json").status_code, 200)
        self.assertEqual(self.client.post(reverse("nfc-cards-activate-assigned", args=[linked.assigned_card_id])).status_code, 200)
        for card_id, code in [(independent.assigned_card_id, 400), (foreign.assigned_card_id, 403)]:
            self.assertEqual(self.client.post(reverse("nfc-cards-activate-assigned", args=[card_id])).status_code, code)
        refreshed = self.client.get(reverse("customer-dashboard")).data["data"]["card_counts"]
        self.assertEqual((refreshed["active"], refreshed["review"]["awaiting_activation"]), (4, 0))

        updated = "https://www.google.com/maps?cid=202"
        programming_url = review_card.programming_url
        edit = self.client.patch(reverse("customer-google-review"), {
            "group_id": str(original.pk), "business_name": "Edited Store", "google_review_url": updated,
        }, format="json")
        self.assertEqual(edit.status_code, 200, edit.data)
        independent.refresh_from_db()
        self.assertEqual(independent.review_url, destination)
        self.assertEqual(review_card.programming_url, programming_url)
        self.assertEqual(self.client.get(reverse("nfc-cards-resolve", args=[review_card.uid])).data["data"]["redirect_url"], updated)

    def test_purchaser_only_cannot_list_the_recipients_cards(self):
        buyer = make_user("buyer-only@example.com")
        paid_card_slots(buyer, self.other_user, "REVIEW", ["ACTIVE"], business="Gift")
        self.client.force_authenticate(buyer)
        self.assertEqual(self.client.get(reverse("nfc-my-card")).status_code, 403)
        self.assertEqual(self.client.get(reverse("customer-dashboard")).status_code, 403)
        self.assertFalse(self.client.get(reverse("customer-google-review")).data["data"]["eligible"])
