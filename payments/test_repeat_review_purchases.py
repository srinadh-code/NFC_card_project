from decimal import Decimal
from urllib.parse import unquote, urlsplit

from django.core.cache import cache
from django.test import override_settings
from django.urls import reverse
from rest_framework.test import APITestCase

from accounts.models import User
from analytics.models import TapEvent
from customer_management.customer_cart.services import add_item
from orders.models import Order, Transaction
from payments import test_review_configurations as fixtures
from payments.models import CheckoutSession
from payments.tests import REVIEW_DETAILS
from profiles.models import Profile


REVIEW_PRODUCT = "PRD-NEXORA-GOOGLE-REVIEW"


@override_settings(**fixtures.ReviewConfigurationTests._overridden_settings)
class RepeatReviewPurchaseTests(APITestCase):
    setUp = fixtures.ReviewConfigurationTests.setUp
    _fake_create_order = fixtures.ReviewConfigurationTests._fake_create_order
    _email_token = fixtures.ReviewConfigurationTests._email_token
    _with_token = fixtures.ReviewConfigurationTests._with_token
    _checkout = fixtures.ReviewConfigurationTests._checkout
    _verify = fixtures.ReviewConfigurationTests._verify
    payload = fixtures.ReviewConfigurationTests.payload
    pay = fixtures.ReviewConfigurationTests.pay
    assign = fixtures.ReviewConfigurationTests.assign
    save_destination = fixtures.ReviewConfigurationTests.save_destination

    def quote(self, selection):
        return self.client.post(reverse("existing-profile-quote"), selection, format="json")

    def repeat_checkout(self, buyer, selection, recipients=None):
        return self.client.post(reverse("razorpay-checkout"), {
            "address_id": buyer.addresses.first().pk, "provider": "razorpay",
            "recipients": [{}] if recipients is None else recipients,
            "existing_profile_purchase": selection, "amount": 1,
        }, format="json")

    def test_individual_and_shared_repeats_for_same_email_keep_distinct_groups(self):
        email = "repeat-review@example.com"
        individual_payload = self.payload(1, "INDIVIDUAL", buyer=email, recipient=email)
        individual_payload["recipients"][0]["email"] = email
        _, individual = self.pay(individual_payload)
        _, shared = self.pay(self.payload(2, "SHARED", buyer=email, recipient=email))
        buyer = individual.customer
        buyer.must_change_password = False
        buyer.recipient_setup_required = False
        buyer.save(update_fields=["must_change_password", "recipient_setup_required"])
        self.assertEqual(shared.customer_id, buyer.pk)

        origins = [individual.recipients.first(), shared.recipients.first()]
        destinations = ["https://www.google.com/maps?cid=1000001", "https://www.google.com/maps?cid=1000002"]
        for order, origin, destination in zip((individual, shared), origins, destinations):
            self.assertEqual(origin.user_id, buyer.pk)
            self.client.force_authenticate(buyer)
            self.save_destination(origin.pk, destination)
            response = self.assign(order, [{"recipient_id": row.pk, "new_card": {}} for row in order.recipients.all()])
            self.assertEqual(response.status_code, 200, response.data)

        cart_line = add_item(buyer, {"product_id": "PRD-NEXORA-CUSTOM", "card_type": "CUSTOM", "color_name": "Black", "qty": 1})
        identities = User.objects.filter(role="CUSTOMER").count(), Profile.objects.count()
        self.client.force_authenticate(buyer)
        orders = self.client.get(reverse("repeat-purchase-orders"), {"page_size": 1}).data
        self.assertEqual(orders["pagination"]["count"], 2)
        self.assertEqual(orders["data"][0]["review_groups"][0]["review_group_id"], origins[1].pk)
        orders = self.client.get(reverse("repeat-purchase-orders"), {"page": 2, "page_size": 1}).data
        self.assertEqual(orders["data"][0]["review_groups"][0]["review_group_id"], origins[0].pk)

        for index, (original, origin, destination) in enumerate(zip((individual, shared), origins, destinations)):
            with self.subTest(mode=origin.profile_configuration):
                cache.clear()
                self.client.force_authenticate(buyer)
                selection = {"source_id": origin.pk, "product_id": REVIEW_PRODUCT, "qty": 2 + index}
                quote = self.quote(selection)
                self.assertEqual(quote.status_code, 200, quote.data)
                cart = quote.data["data"]["cart"]
                line, = cart["items"]
                self.assertEqual((line["qty"], line["card_type"], line["repeat_recipient"]["review_group_id"]),
                                 (selection["qty"], "REVIEW", origin.pk))
                self.assertEqual((line["repeat_recipient"]["business_name"], line["repeat_recipient"]["google_review_url"]),
                                 ("Restaurant", destination))
                response = self.repeat_checkout(buyer, selection, [{"business_name": "Ignored", "google_review_url": "https://example.test/"}])
                self.assertEqual(response.status_code, 201, response.data)
                checkout = response.data["data"]
                session = CheckoutSession.objects.get(public_id=checkout["checkout_id"])
                self.assertEqual(session.amount, Decimal(str(cart["total"])))
                self.assertEqual(self.create_order.call_args.args[0], session.amount_paise)
                payment = self._verify(checkout, payment_id=f"pay_repeat_review_{index}")
                self.assertEqual(payment.status_code, 200, payment.data)
                order_id = payment.data["data"]["order_id"]
                self.assertEqual(self._verify(checkout, payment_id=f"pay_repeat_review_{index}").data["data"]["order_id"], order_id)
                repeat = Order.objects.get(pk=order_id)
                self.assertEqual(repeat.items.get().repeat_source_id, origin.pk)
                self.assertTrue(Transaction.objects.filter(order=repeat, status="PAID").exists())
                rows = list(repeat.recipients.all())
                self.assertEqual(len(rows), selection["qty"])
                self.assertEqual({(row.repeat_source_id, row.user_id, row.review_url) for row in rows}, {(origin.pk, buyer.pk, "")})

                other = origins[1 - index]
                request_rows = [{"recipient_id": row.pk, "new_card": {}} for row in rows]
                self.assertEqual(self.assign(repeat, request_rows, other.pk).status_code, 400)
                selector = self.client.get(reverse("admin-card-assignment-orders"), {"review_group_id": origin.pk})
                self.assertEqual([order["id"] for order in selector.data["data"]], [repeat.pk])
                assigned = self.assign(repeat, request_rows, origin.pk)
                self.assertEqual(assigned.status_code, 200, assigned.data)
                self.assertEqual(assigned.data["data"]["assigned"], selection["qty"])
                detail = self.client.get(reverse("admin-order-detail", args=[repeat.pk])).data["data"]
                self.assertEqual(detail["purchase_configuration"], "EXISTING_REVIEW")
                self.assertEqual(detail["configuration_targets"][0]["review_group_id"], origin.pk)
                detail = self.client.get(reverse("admin-review-group-detail", args=[origin.pk])).data["data"]
                physical_count = original.items.get().qty + selection["qty"]
                self.assertEqual((detail["configuration"], detail["assigned"], detail["remaining"]),
                                 (origin.profile_configuration, physical_count, 0))
                self.assertEqual({(order["id"], order["additional_cards"]) for order in detail["orders"]},
                                 {(original.pk, False), (repeat.pk, True)})
                self.assertEqual({card["configuration"] for card in detail["cards"] if card["order_id"] == repeat.pk}, {"EXISTING"})
                inventory = self.client.get(reverse("admin-cards"), {"group_key": f"review:{origin.pk}"})
                self.assertEqual(inventory.data["pagination"]["count"], physical_count)

                self.client.force_authenticate(buyer)
                workspace = self.client.get(reverse("customer-google-review"), {"group_id": origin.pk}).data["data"]
                self.assertEqual({group["id"] for group in workspace["groups"]}, {str(row.pk) for row in origins})
                self.assertEqual((workspace["total_cards"], workspace["google_review_url"]), (physical_count, destination))
                cards = workspace["cards"]
                self.assertEqual(len({card["programming_url"] for card in cards}), physical_count)
                paths = [reverse("nfc-cards-resolve", args=[unquote(urlsplit(card["programming_url"]).path.rsplit("/", 1)[-1])])
                         for card in cards]
                self.assertEqual(self.client.get(paths[1]).status_code, 404)
                for card, path in zip(cards, paths):
                    self.assertEqual(self.client.post(reverse("nfc-cards-activate-assigned", args=[card["id"]])).status_code, 200)
                    scan = self.client.get(path, {"redirect": 1})
                    self.assertEqual((scan.status_code, scan["Location"]), (302, destination))
                    self.assertEqual(TapEvent.objects.filter(card_id=card["id"], action=TapEvent.Action.REVIEW_TAP).count(), 1)
                replacement = f"https://www.google.com/maps?cid={2000001 + index}"
                self.save_destination(origin.pk, replacement)
                self.assertTrue(all(self.client.get(path, {"redirect": 1})["Location"] == replacement for path in paths))
                deactivated = self.client.post(reverse("nfc-deactivate"), {"uid": cards[0]["uid"]}, format="json")
                self.assertEqual(deactivated.status_code, 200, deactivated.data)
                self.assertEqual(self.client.get(paths[0]).status_code, 404)
                self.assertEqual(self.client.get(paths[1]).status_code, 200)
                eligible = self.client.get(reverse("repeat-purchase-orders")).data["data"]
                repeat_entry = next(row for row in eligible if row["id"] == repeat.pk)
                group, = repeat_entry["review_groups"]
                self.assertEqual((group["source_id"], group["review_group_id"], group["original_order_number"]),
                                 (origin.pk, origin.pk, original.order_number))
                self.assertEqual((group["configuration"], group["purchase_configuration"]),
                                 (origin.profile_configuration, "EXISTING"))
                self.assertEqual((group["destination"], group["purchased_cards"], group["existing_cards"]),
                                 (replacement, physical_count, physical_count))

        self.assertEqual((User.objects.filter(role="CUSTOMER").count(), Profile.objects.count()), identities)
        self.assertEqual(list(cart_line.cart.items.values_list("pk", "qty")), [(cart_line.pk, 1)])

    def test_review_selection_requires_purchaser_and_original_paid_group(self):
        _, order = self.pay(self.payload())
        order.recipients.update(profile=None, review_business_name="", review_url="")
        source, other_slot, *_ = order.recipients.all()
        buyer = order.customer
        selection = {"source_id": source.pk, "product_id": REVIEW_PRODUCT, "qty": 2}
        self.client.force_authenticate(source.user)
        self.assertEqual(self.client.get(reverse("repeat-purchase-orders")).data["data"], [])
        self.assertEqual(self.quote(selection).status_code, 400)
        self.client.force_authenticate(buyer)
        eligible, = self.client.get(reverse("repeat-purchase-orders")).data["data"]
        group, = eligible["review_groups"]
        self.assertEqual(eligible["profiles"], [])
        self.assertEqual((group["review_group_id"], group["recipient_email"], group["destination"]),
                         (source.pk, source.user.email, None))
        self.assertEqual(self.quote(selection).status_code, 200)
        self.assertEqual(self.quote({**selection, "source_id": other_slot.pk}).status_code, 400)
        self.assertEqual(self.quote({**selection, "product_id": "PRD-NEXORA-CUSTOM"}).status_code, 400)
        self.assertEqual(self.repeat_checkout(buyer, selection, [{"email": "different@example.com"}]).status_code, 400)
        order.transactions.update(status=Order.PaymentStatus.PENDING)
        self.assertEqual(self.quote(selection).status_code, 400)
        self.assertEqual(self.client.get(reverse("repeat-purchase-orders")).data["data"], [])

    def test_mixed_order_lists_each_eligible_profile_and_review_configuration(self):
        payload = self.payload(2, "INDIVIDUAL")
        payload["items"].extend([
            {"product_id": "PRD-NEXORA-CUSTOM", "qty": 1, "profile_configuration": "INDIVIDUAL"},
            {"product_id": "PRD-NEXORA-CUSTOM", "qty": 2, "profile_configuration": "SHARED"},
            {"product_id": REVIEW_PRODUCT, "qty": 2, "profile_configuration": "SHARED"},
        ])
        payload["recipients"].extend([
            {"full_name": name, "email": email, "phone": "9876543210"}
            for name, email in [
                ("Individual Profile Owner", "individual-profile@example.com"),
                ("Shared Profile Owner", "shared-profile@example.com"),
                ("Shared Review Owner", "shared-review@example.com"),
            ]
        ])
        payload["recipients"][-1].update(REVIEW_DETAILS)
        _, order = self.pay(payload)
        self.client.force_authenticate(order.customer)
        first, = self.client.get(reverse("repeat-purchase-orders")).data["data"]
        self.assertEqual(first["profiles"], [])
        self.assertEqual(len(first["review_groups"]), 3)
        for mode in ("INDIVIDUAL", "SHARED"):
            source = order.recipients.filter(card_type="CUSTOM", profile_configuration=mode).first()
            self.client.force_authenticate(source.user)
            consent = self.client.post(reverse("repeat-purchase-consents"), {"source_id": source.pk, "approved": True}, format="json")
            self.assertEqual(consent.status_code, 200, consent.data)
        self.client.force_authenticate(order.customer)
        entry, = self.client.get(reverse("repeat-purchase-orders")).data["data"]
        self.assertEqual((entry["order_number"], entry["date"], entry["quantity"], entry["status"]),
                         (order.order_number, order.placed_at, 7, order.status))
        self.assertEqual((entry["profile_quantity"], entry["review_quantity"]), (3, 4))
        self.assertEqual({(p["configuration"], p["product_name"], p["full_name"]) for p in entry["profiles"]},
                         {("INDIVIDUAL", "GATEWAY Custom", "Individual Profile Owner"),
                          ("SHARED", "GATEWAY Custom", "Shared Profile Owner")})
        groups = entry["review_groups"]
        self.assertEqual([group["configuration"] for group in groups].count("INDIVIDUAL"), 2)
        self.assertEqual([group["configuration"] for group in groups].count("SHARED"), 1)
        self.assertEqual(len({group["review_group_id"] for group in groups}), 3)
