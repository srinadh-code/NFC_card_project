"""Offline end-to-end Review purchase groups, ownership, assignment and resolver tests."""
import uuid
from importlib import import_module
from urllib.parse import unquote, urlsplit
from unittest.mock import patch

from django.core import mail
from django.core.cache import cache
from django.db import connection
from django.test import override_settings, TransactionTestCase
from django.urls import reverse
from rest_framework.test import APITestCase

from accounts.models import User
from analytics.models import TapEvent
from admin_api.orders.services import apply_status_transition
from common.test_utils import make_user
from customer_management.customer_addresses.models import CustomerAddress
from customer_management.customer_cart.models import Cart
from customer_management.customer_cart.services import add_item, update_item_quantity
from nfc_cards.fulfilment import order_fulfilment, fulfilment_orders
from nfc_cards.models import NfcCard
from orders.models import Order, OrderRecipient, RecipientEmailAllocation, RecipientEmailReservation
from orders.services import get_allowed_templates
from payments import tests as fixtures
from payments.models import CheckoutSession
from payments.services import checkout_product_slots, validate_recipients

DESTINATION = "https://search.google.com/local/writereview?placeid=ChIJTestBusiness"
REPLACEMENT = "https://www.google.com/maps?cid=123456789"


@override_settings(RAZORPAY_KEY_ID="rzp_test_key", RAZORPAY_KEY_SECRET=fixtures.KEY_SECRET,
                   RAZORPAY_WEBHOOK_SECRET=fixtures.WEBHOOK_SECRET, ONBOARDING_EMAIL_SYNC=True,
                   BREVO_API_KEY="", EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
                   PUBLIC_NFC_BASE_URL="https://cards.example.com", DUMMY_PAYMENTS_ENABLED=False)
class ReviewConfigurationTests(APITestCase):
    _fake_create_order = fixtures.RazorpayOnboardingTests._fake_create_order
    _email_token = fixtures.RazorpayOnboardingTests._email_token
    _with_token = fixtures.RazorpayOnboardingTests._with_token
    _checkout = fixtures.RazorpayOnboardingTests._checkout
    _verify = fixtures.RazorpayOnboardingTests._verify
    _webhook = fixtures.RazorpayOnboardingTests._webhook

    def setUp(self):
        cache.clear()
        fixtures.RazorpayOnboardingTests.setUp(self)

    def payload(self, qty=3, mode="SHARED", buyer="buyer@example.com", recipient="manager@example.com"):
        data = fixtures._guest_payload(email=buyer, qty=qty, product_id="PRD-NEXORA-GOOGLE-REVIEW")
        data["items"][0]["profile_configuration"] = mode
        data["recipients"] = [{"full_name": "Review Manager", "email": recipient if mode == "SHARED" else f"{n}-{recipient}",
                               "phone": "9876543210", **fixtures.REVIEW_DETAILS} for n in range(1 if mode == "SHARED" else qty)]
        return data

    def pay(self, payload):
        cache.clear()
        checkout = self._checkout(payload)
        response = self._verify(checkout, payment_id=f"pay_{self._order_seq}")
        self.assertEqual(response.status_code, 200, response.data)
        return checkout, Order.objects.get(pk=response.data["data"]["order_id"])

    def assign(self, order, rows, review_group_id=None):
        admin = User.objects.filter(role="ADMIN").first() or make_user(email="admin@example.com", role="ADMIN", is_staff=True)
        self.client.force_authenticate(admin)
        body = {"request_id": str(uuid.uuid4()), "cards": rows}
        if review_group_id is not None:
            body["review_group_id"] = review_group_id
        return self.client.post(reverse("admin-order-fulfilment", args=[order.pk]), body, format="json")

    def owner(self, order):
        owner = order.recipients.first().user
        owner.must_change_password = False
        owner.is_active = True
        owner.save(update_fields=["must_change_password", "is_active"])
        self.client.force_authenticate(owner)
        return owner

    def save_destination(self, group_id, destination=DESTINATION):
        result = self.client.patch(reverse("customer-google-review"),
                                   {"group_id": str(group_id), "business_name": "Restaurant", "google_review_url": destination}, format="json")
        self.assertEqual(result.status_code, 200, result.data)
        return result.data["data"]

    def test_shared_quantities_preserve_payment_accounts_allocations_email_and_zero_digital_entitlement(self):
        for qty in (1, 3, 5, 10):
            with self.subTest(qty=qty):
                checkout, order = self.pay(self.payload(qty, buyer=f"buyer{qty}@example.com", recipient=f"owner{qty}@example.com"))
                rows = order.recipients.all()
                self.assertEqual(rows.count(), qty)
                self.assertEqual(len(set(rows.values_list("user_id", flat=True))), 1)
                self.assertEqual(len(set(rows.values_list("email_allocation_id", flat=True))), 1)
                self.assertEqual(rows.first().email_allocation.card_type, "REVIEW")
                self.assertEqual(list(rows.values_list("review_business_name", "review_url")), [
                    (fixtures.REVIEW_DETAILS["business_name"], fixtures.REVIEW_DETAILS["google_review_url"]),
                    *(("", "") for _ in range(qty - 1)),
                ])
                self.assertNotEqual(rows.first().user_id, order.customer_id)
                self.assertFalse(set(get_allowed_templates(rows.first().user)) & {"luxury", "nature", "future"})
                before = (User.objects.count(), Order.objects.count(), len(mail.outbox))
                self._verify(checkout, payment_id=f"pay_{self._order_seq}")
                self.assertEqual((User.objects.count(), Order.objects.count(), len(mail.outbox)), before)
                mail.outbox.clear()
                apply_status_transition(order, "PROCESSING")
                self.assertEqual(len(mail.outbox), 1)
                apply_status_transition(order, "PROCESSING")
                self.assertEqual(len(mail.outbox), 1)
                group = order_fulfilment(fulfilment_orders(Order.objects.filter(pk=order.pk)).get())["groups"][0]
                self.assertEqual((group["digital_profiles"], group["review_destinations"]), (0, 1))

    def test_individual_and_mixed_purchases_keep_separate_recipients_and_card_categories(self):
        _, individual = self.pay(self.payload(3, "INDIVIDUAL"))
        self.assertEqual(individual.recipients.values("user_id").distinct().count(), 3)
        result = self.assign(individual, [{"recipient_id": row.pk, "new_card": {}} for row in individual.recipients.all()])
        self.assertEqual(result.status_code, 200, result.data)
        for index, row in enumerate(individual.recipients.select_related("assigned_card")):
            self.client.force_authenticate(row.user)
            url = f"https://maps.google.com/?cid={123456 + index}"
            self.save_destination(row.pk, url)
            NfcCard.objects.filter(pk=row.assigned_card_id).update(status="ACTIVE")
            owner = row.user
            owner.must_change_password = False
            owner.save(update_fields=["must_change_password"])
            token = unquote(urlsplit(row.assigned_card.programming_url).path.rsplit("/", 1)[-1])
            self.client.force_authenticate(None)
            resolved = self.client.get(reverse("nfc-cards-resolve", args=[token]), {"redirect": 1})
            self.assertEqual((resolved.status_code, resolved["Location"]), (302, url))
        self.client.force_authenticate(None)
        data = self.payload(3, buyer="mixed@example.com", recipient="mixed-manager@example.com")
        data["items"].append({"product_id": "PRD-NEXORA-CUSTOM", "qty": 2, "profile_configuration": "SHARED"})
        data["recipients"].append({"full_name": "Digital Owner", "email": "mixed-manager@example.com", "phone": "9876543210"})
        _, mixed = self.pay(data)
        self.assertEqual(mixed.recipients.count(), 5)
        self.assertEqual(mixed.recipients.values("user_id").distinct().count(), 1)
        self.assertEqual(mixed.recipients.values("email_allocation_id").distinct().count(), 2)
        self.client.force_authenticate(User.objects.get(role="ADMIN"))
        listed = self.client.get(reverse("admin-customers"), {"search": "mixed-manager@example.com"}).data["data"]
        self.assertEqual([(row["recipient_allocation_count"], row["profile_status"]) for row in listed], [(5, "ACTIVE")])

    def test_partial_inventory_and_registered_assignment_signed_urls_common_updates_and_independent_status(self):
        _, order = self.pay(self.payload(5))
        rows = list(order.recipients.all())
        inventory = NfcCard.objects.create(card_type="REVIEW", uid="EXISTING-REVIEW", serial_number="EXISTING-REVIEW")
        bad = NfcCard.objects.create(uid="WRONG-TYPE", serial_number="WRONG-TYPE")
        before = NfcCard.objects.count()
        failure = self.assign(order, [{"recipient_id": rows[0].pk, "new_card": {}}, {"recipient_id": rows[1].pk, "card_id": bad.pk}])
        self.assertEqual(failure.status_code, 400)
        self.assertEqual(NfcCard.objects.count(), before)
        self.assertFalse(order.recipients.filter(assigned_card__isnull=False).exists())
        first = self.assign(order, [{"recipient_id": rows[0].pk, "card_id": inventory.pk}, {"recipient_id": rows[1].pk, "new_card": {}}])
        self.assertEqual(first.status_code, 200, first.data)
        self.assertEqual((first.data["data"]["assigned"], first.data["data"]["remaining"]), (2, 3))
        last = self.assign(order, [{"recipient_id": row.pk, "new_card": {}} for row in rows[2:]])
        self.assertEqual(last.status_code, 200, last.data)
        self.assertEqual(last.data["data"]["remaining"], 0)
        duplicate = self.assign(order, [{"recipient_id": rows[0].pk, "new_card": {}}])
        self.assertEqual(duplicate.status_code, 400)
        owner = self.owner(order)
        saved = self.save_destination(rows[0].pk)
        self.assertEqual((saved["total_cards"], len(saved["cards"]), len(saved["groups"])), (5, 5, 1))
        self.assertEqual(saved["configuration"], "SHARED")
        self.assertFalse(saved["digital_access"])
        cards = list(NfcCard.objects.filter(user=owner))
        links = {card.pk: card.programming_url for card in cards}
        self.assertEqual(len(set(links.values())), 5)
        for card in cards:
            activated = self.client.post(reverse("nfc-cards-activate-assigned", args=[card.pk]), {}, format="json")
            self.assertEqual(activated.status_code, 200, activated.data)
        for destination in (DESTINATION, REPLACEMENT):
            self.save_destination(rows[0].pk, destination)
            for card in cards:
                card.refresh_from_db()
                self.assertEqual(card.programming_url, links[card.pk])
                identifier = unquote(urlsplit(links[card.pk]).path.rsplit("/", 1)[-1])
                response = self.client.get(reverse("nfc-cards-resolve", args=[identifier]))
                self.assertEqual(response.status_code, 200, response.data)
                self.assertEqual(response.data["data"]["redirect_url"], destination)
        NfcCard.objects.filter(pk=cards[0].pk).update(status="BLOCKED")
        self.assertEqual(self.client.get(reverse("nfc-cards-resolve", args=[cards[0].uid])).status_code, 404)
        self.assertEqual(self.client.get(reverse("nfc-cards-resolve", args=[cards[1].uid])).status_code, 200)
        refreshed = self.client.get(reverse("customer-google-review"), {"group_id": rows[0].pk}).data["data"]
        self.assertEqual(refreshed["google_review_url"], REPLACEMENT)
        self.assertIn(refreshed["qr_url"], {links[card.pk] for card in cards[1:]})
        self.assertGreaterEqual(refreshed["stats"]["taps"], 5)

    def test_same_owner_distinct_business_groups_legacy_cards_authorization_and_inventory_counts(self):
        _, first = self.pay(self.payload())
        owner = self.owner(first)
        first_id = first.recipients.first().pk
        self.save_destination(first_id)
        self.client.force_authenticate(None)
        _, second = self.pay(self.payload(3, buyer=owner.email, recipient=owner.email))
        second_id = second.recipients.first().pk
        self.assertEqual(second.recipients.first().user_id, owner.pk)
        self.assertEqual(RecipientEmailAllocation.objects.filter(normalized_email=owner.email, card_type="REVIEW").count(), 1)
        for order in (first, second):
            response = self.assign(order, [{"recipient_id": row.pk, "new_card": {}} for row in order.recipients.all()])
            self.assertEqual(response.status_code, 200, response.data)
        inventory = self.client.get(reverse("admin-cards"), {"view": "profiles", "configuration": "REVIEW_SHARED"}).data
        self.assertEqual(inventory["inventory_summary"], {"total": 6, "active": 0, "inactive": 0, "lost": 0,
                                                       "shared": 0, "individual": 0, "existing": 0, "review": 6, "unassigned": 0})
        self.assertEqual(inventory["profile_count"], 0)
        self.assertEqual(len(inventory["data"]), 2)
        self.assertEqual({row["total_cards"] for row in inventory["data"]}, {3})
        self.assertTrue(all(row["profile_id"] is None and row["key"].startswith("review:") for row in inventory["data"]))
        profiles = self.client.get(reverse("admin-profiles")).data["data"]
        self.assertNotIn(owner.profile.pk, {row["id"] for row in profiles})
        groups = self.client.get(reverse("admin-review-groups"), {"search": owner.email}).data["data"]
        self.assertEqual({group["id"]: group["destination"] for group in groups},
                         {str(first_id): DESTINATION, str(second_id): fixtures.REVIEW_DETAILS["google_review_url"]})
        listed = self.client.get(reverse("admin-customers"), {"search": owner.email}).data["data"]
        self.assertEqual([(row["id"], row["recipient_allocation_count"], row["profile_status"]) for row in listed], [(owner.pk, 6, None)])
        self.client.force_authenticate(owner)
        ambiguous = self.client.patch(reverse("customer-google-review"), {"google_review_url": REPLACEMENT}, format="json")
        self.assertEqual(ambiguous.status_code, 400)
        self.save_destination(second.recipients.first().pk, REPLACEMENT)
        self.assertEqual(OrderRecipient.objects.get(pk=first_id).review_url, DESTINATION)
        owner.profile.google_review_url = DESTINATION
        owner.profile.save(update_fields=["google_review_url"])
        legacy = NfcCard.objects.create(uid="LEGACY-REVIEW", serial_number="LEGACY-REVIEW", card_type="REVIEW", user=owner, status="ACTIVE")
        self.assertEqual(self.client.get(reverse("nfc-cards-resolve", args=[legacy.uid])).data["data"]["redirect_url"], DESTINATION)
        self.save_destination(second.recipients.first().pk, REPLACEMENT)
        owner.profile.refresh_from_db()
        self.assertEqual(owner.profile.google_review_url, DESTINATION)
        self.client.force_authenticate(User.objects.get(role="ADMIN"))
        legacy_group = self.client.get(reverse("admin-review-group-detail", args=[f"legacy:{owner.pk}"])).data["data"]
        self.assertEqual((legacy_group["configuration"], legacy_group["purchased"], legacy_group["assigned"]), ("LEGACY", None, 1))
        self.assertEqual(legacy_group["cards"][0]["programming_url"], legacy.programming_url)
        self.assertEqual(legacy_group["destination"], DESTINATION)
        self.client.force_authenticate(first.customer)
        self.assertEqual(self.client.patch(reverse("customer-google-review"), {"group_id": first_id, "google_review_url": REPLACEMENT}, format="json").status_code, 403)
        self.client.force_authenticate(make_user(email="unrelated@example.com"))
        self.assertEqual(self.client.get(reverse("customer-google-review"), {"group_id": first_id}).status_code, 400)

    def test_admin_group_scopes_assignment_and_three_links_redirect_after_configuration(self):
        _, order = self.pay(self.payload())
        # Simulate an order paid before checkout began collecting this destination.
        order.recipients.update(review_business_name="", review_url="")
        rows = list(order.recipients.all())
        owner = self.owner(order)
        group_id = rows[0].pk
        group_url = reverse("admin-review-group-detail", args=[group_id])
        list_url = reverse("admin-review-groups")
        self.assertEqual(self.client.get(list_url).status_code, 403)
        self.assertEqual(self.client.get(group_url).status_code, 403)

        admin = make_user("admin@example.com", role="ADMIN", is_staff=True)
        self.client.force_authenticate(admin)
        groups = self.client.get(list_url, {"search": order.order_number}).data["data"]
        group, = groups
        self.assertEqual((group["id"], group["destination"], group["configuration"]), (str(group_id), None, "SHARED"))
        self.assertEqual((group["purchased"], group["assigned"], group["remaining"]), (3, 0, 3))
        self.assertEqual(group["orders"][0]["recipient_id"], group_id)
        nav = self.client.get(reverse("admin-order-detail", args=[order.pk])).data["data"]["configuration_targets"]
        self.assertEqual(nav[0]["review_group_id"], group_id)
        selector = reverse("admin-card-assignment-orders")
        self.assertEqual(self.client.get(selector, {"review_group_id": group_id}).data["data"][0]["id"], order.pk)

        first = self.assign(order, [{"recipient_id": rows[0].pk, "new_card": {}}], group_id)
        self.assertEqual(first.status_code, 200, first.data)
        partial = self.client.get(group_url).data["data"]
        self.assertEqual((partial["assigned"], partial["remaining"]), (1, 2))
        inventory = NfcCard.objects.create(card_type="REVIEW", uid="SHARED-INV", serial_number="SHARED-INV")
        last = self.assign(order, [{"recipient_id": rows[1].pk, "card_id": inventory.pk},
                                   {"recipient_id": rows[2].pk, "new_card": {}}], group_id)
        self.assertEqual(last.status_code, 200, last.data)
        self.assertEqual(self.client.get(selector, {"review_group_id": group_id}).data["data"], [])
        detail = self.client.get(group_url).data["data"]
        self.assertEqual((detail["assigned"], detail["remaining"], detail["active"]), (3, 0, 0))
        cards = detail["cards"]
        self.assertEqual({card["review_group"] for card in cards}, {str(group_id)})
        links = [card["programming_url"] for card in cards]
        self.assertEqual(len(set(links)), 3)
        paths = [reverse("nfc-cards-resolve", args=[unquote(urlsplit(url).path.rsplit("/", 1)[-1])]) for url in links]
        programming = reverse("admin-card-programming", args=[cards[0]["id"]])
        self.assertEqual(self.client.post(programming, {"confirmed": True}, format="json").status_code, 400)

        self.client.force_authenticate(owner)
        for card in cards:
            response = self.client.post(reverse("nfc-cards-activate-assigned", args=[card["id"]]))
            self.assertEqual(response.status_code, 200, response.data)
        self.client.force_authenticate(None)
        self.assertEqual(self.client.get(paths[0], {"redirect": 1}).status_code, 404)

        qr_url = None
        for destination in (DESTINATION, REPLACEMENT):
            self.client.force_authenticate(owner)
            workspace = self.save_destination(group_id, destination)
            self.assertEqual(workspace["qr_url"], qr_url or workspace["qr_url"])
            qr_url = workspace["qr_url"]
            self.client.force_authenticate(None)
            for path in paths:
                response = self.client.get(path, {"redirect": 1})
                self.assertEqual((response.status_code, response["Location"]), (302, destination))
                self.assertIn("no-store", response["Cache-Control"])

        self.client.force_authenticate(admin)
        self.assertEqual(self.client.post(programming, {"confirmed": True}, format="json").status_code, 200)
        refreshed = self.client.get(group_url).data["data"]
        self.assertEqual((refreshed["programmed"], refreshed["active"], refreshed["destination"]), (1, 3, REPLACEMENT))
        self.assertEqual([card["programming_url"] for card in refreshed["cards"]], links)
        self.assertEqual({card["business_name"] for card in refreshed["cards"]}, {"Restaurant"})

    def test_individual_admin_group_rejects_other_slots_from_same_order(self):
        _, order = self.pay(self.payload(3, "INDIVIDUAL"))
        rows = list(order.recipients.all())
        group_id = rows[1].pk
        response = self.assign(order, [{"recipient_id": rows[0].pk, "new_card": {}},
                                       {"recipient_id": group_id, "new_card": {}}], group_id)
        self.assertEqual(response.status_code, 400)
        self.assertEqual(NfcCard.objects.count(), 0)
        scoped = self.client.get(reverse("admin-order-fulfilment", args=[order.pk]), {"review_group_id": group_id}).data["data"]
        self.assertEqual(scoped["purchased"], 1)
        self.assertEqual([slot["id"] for group in scoped["groups"] for slot in group["slots"]], [group_id])
        groups = self.client.get(reverse("admin-review-groups"), {"search": order.pk}).data["data"]
        self.assertEqual({group["id"] for group in groups}, {str(row.pk) for row in rows})
        self.assertEqual({group["configuration"] for group in groups}, {"INDIVIDUAL"})

    def test_review_cart_modes_and_secure_duplicate_recipient_validation(self):
        buyer = make_user(email="cart-review@example.com")
        base = {"product_id": "PRD-NEXORA-GOOGLE-REVIEW", "card_type": "REVIEW", "name": "ignored", "color_name": "White", "qty": 1}
        one = add_item(buyer, base)
        shared = add_item(buyer, {**base, "qty": 3, "profile_configuration": "SHARED"})
        self.assertNotEqual(one.pk, shared.pk)
        self.assertEqual(Cart.objects.get(customer=buyer).items.count(), 2)
        update_item_quantity(shared, 5)
        shared.refresh_from_db()
        self.assertEqual((shared.qty, shared.profile_configuration), (5, "SHARED"))
        slots = checkout_product_slots([{"product_id": "REVIEW", "card_type": "REVIEW", "qty": 3}])
        repeated = [{"full_name": "Owner", "email": "duplicate@example.com", "phone": "9876543210", **fixtures.REVIEW_DETAILS}] * 3
        self.assertEqual(len(validate_recipients(repeated, 3, buyer.email, product_slots=slots)), 3)

    def test_new_review_requires_business_settings_before_session_or_gateway_order(self):
        for mode, changes, field in [
            ("INDIVIDUAL", {"business_name": ""}, "business_name"),
            ("INDIVIDUAL", {"google_review_url": "https://maps.google.com.evil.example/maps?cid=1"}, "google_review_url"),
            ("SHARED", {"google_review_url": ""}, "google_review_url"),
        ]:
            with self.subTest(mode=mode, field=field):
                cache.clear()
                payload = self.payload(3, mode)
                index = 2 if mode == "INDIVIDUAL" else 0
                payload["recipients"][index].update(changes)
                response = self.client.post(reverse("razorpay-checkout"), self._with_token(payload), format="json")
                self.assertEqual(response.status_code, 400, response.data)
                self.assertIn(field, response.data["errors"]["recipients"][str(index)])
                self.assertFalse(CheckoutSession.objects.exists())
        self.create_order.assert_not_called()

    def test_duplicate_email_individual_checkout_saves_three_independent_destinations(self):
        payload = self.payload(3, "INDIVIDUAL")
        destinations = [f"https://www.google.com/maps?cid={100001 + index}" for index in range(3)]
        for index, row in enumerate(payload["recipients"]):
            row.update(email="same-recipient@example.com", business_name=f"Business {index + 1}", google_review_url=destinations[index])
        payload["recipients"][1]["google_review_url"] = "https://maps.app.goo.gl/Fixture"
        with patch("nfc_cards.review_urls._expand_short_link", return_value=destinations[1]) as expand:
            checkout = self._checkout(payload)
            session = CheckoutSession.objects.get(public_id=checkout["checkout_id"])
            self.assertEqual([row["google_review_url"] for row in session.recipients], destinations)
            self.assertEqual(RecipientEmailReservation.objects.filter(checkout_session_id=session.public_id).count(), 1)
            payment = self._verify(checkout)
        expand.assert_called_once_with("https://maps.app.goo.gl/Fixture")
        self.assertEqual(payment.status_code, 200, payment.data)
        order = Order.objects.get(pk=payment.data["data"]["order_id"])
        rows = list(order.recipients.all())
        self.assertEqual([row.review_url for row in rows], destinations)
        self.assertEqual(len({row.user_id for row in rows}), 1)
        self.assertEqual(len({row.email_allocation_id for row in rows}), 1)
        assignment = self.assign(order, [{"recipient_id": row.pk, "new_card": {}} for row in rows])
        self.assertEqual(assignment.status_code, 200, assignment.data)
        slots = assignment.data["data"]["groups"][0]["slots"]
        self.assertEqual([slot["review_destination"] for slot in slots], destinations)
        self.assertEqual([slot["card"]["review_destination"] for slot in slots], destinations)
        links = [slot["card"]["programming_url"] for slot in slots]
        self.assertEqual(len(set(links)), 3)
        first = slots[0]["card"]
        self.assertTrue(first["can_confirm_programming"])
        self.assertTrue(first["requires_readback"])
        self.assertIsNone(first["programmed_at"])
        programming = reverse("admin-card-programming", args=[first["id"]])
        for readback in ("", links[1], destinations[0]):
            response = self.client.post(programming, {"confirmed": True, "readback_url": readback}, format="json")
            self.assertEqual(response.status_code, 400, response.data)
        response = self.client.post(programming, {"confirmed": True, "readback_url": links[0]}, format="json")
        self.assertEqual(response.status_code, 200, response.data)
        first_card = NfcCard.objects.get(pk=first["id"])
        self.assertEqual(first_card.status, NfcCard.Status.ASSIGNED)
        self.assertIsNone(first_card.activated_on)
        self.assertIsNotNone(first_card.programmed_at)
        self.assertFalse(TapEvent.objects.filter(card=first_card).exists())
        self.client.force_authenticate(rows[0].user)
        self.assertEqual(self.client.post(programming, {"confirmed": False}, format="json").status_code, 403)
        owner = self.owner(order)
        for slot, link, destination in zip(slots, links, destinations):
            card = slot["card"]
            identifier = unquote(urlsplit(link).path.rsplit("/", 1)[-1])
            scan = reverse("nfc-cards-resolve", args=[identifier])
            self.client.force_authenticate(None)
            self.assertEqual(self.client.get(scan).status_code, 404)
            self.client.force_authenticate(owner)
            workspace = self.client.get(reverse("customer-google-review"), {"group_id": slot["review_group_id"]}).data["data"]
            self.assertEqual(workspace["google_review_url"], destination)
            self.assertEqual(workspace["business_name"], slot["business_name"])
            self.assertEqual(len(workspace["groups"]), 3)
            self.assertEqual(self.client.post(reverse("nfc-cards-activate-assigned", args=[card["id"]])).status_code, 200)
            self.assertEqual(self.client.get(scan).data["data"]["redirect_url"], destination)
            self.assertEqual(TapEvent.objects.filter(card_id=card["id"], action=TapEvent.Action.REVIEW_TAP).count(), 1)
        self.save_destination(rows[0].pk, REPLACEMENT)
        self.client.force_authenticate(None)
        self.assertEqual(self._verify(checkout).data["data"]["order_id"], order.pk)
        self.assertEqual(list(order.recipients.values_list("review_url", flat=True)), [REPLACEMENT, *destinations[1:]])
        self.assertEqual([row.assigned_card.programming_url for row in order.recipients.all()], links)

    def test_authenticated_checkout_configures_shared_review_in_a_mixed_order(self):
        buyer = make_user("signed-in-review@example.com", phone="9876543210")
        address = CustomerAddress.objects.create(
            customer=buyer, full_name=buyer.full_name, phone=buyer.phone, address_line1="10 Main Road",
            city="Hyderabad", district="Hyderabad", state="Telangana", pincode="500001",
        )
        for product, card_type, mode, qty in [
            ("PRD-NEXORA-CUSTOM", "CUSTOM", "INDIVIDUAL", 1),
            ("PRD-NEXORA-GOOGLE-REVIEW", "REVIEW", "SHARED", 3),
        ]:
            add_item(buyer, {"product_id": product, "card_type": card_type, "profile_configuration": mode,
                            "name": "", "color_name": "Black", "qty": qty})
        self.client.force_authenticate(buyer)
        digital = {"full_name": "Digital Recipient", "email": "digital@example.com", "phone": "9876543211"}
        review = {"full_name": buyer.full_name, "email": buyer.email, "phone": buyer.phone, **fixtures.REVIEW_DETAILS}
        response = self.client.post(reverse("razorpay-checkout"), {
            "address_id": address.pk, "recipients": [{**digital, "google_review_url": "ignored"}, review]
        }, format="json")
        self.assertEqual(response.status_code, 201, response.data)
        payment = self._verify(response.data["data"])
        self.assertEqual(payment.status_code, 200, payment.data)
        order = Order.objects.get(pk=payment.data["data"]["order_id"])
        self.assertEqual(order.recipients.filter(card_type="CUSTOM").get().review_url, "")
        rows = order.recipients.filter(card_type="REVIEW")
        self.assertEqual(rows.count(), 3)
        self.assertEqual(set(rows.values_list("user_id", flat=True)), {buyer.pk})
        self.assertEqual(list(rows.values_list("review_url", flat=True)), [fixtures.REVIEW_DETAILS["google_review_url"], "", ""])

    def test_existing_session_without_business_settings_fulfils_via_webhook(self):
        checkout = self._checkout(self.payload(1, "INDIVIDUAL"))
        session = CheckoutSession.objects.get(public_id=checkout["checkout_id"])
        session.recipients[0].pop("business_name")
        session.recipients[0].pop("google_review_url")
        session.save(update_fields=["recipients"])
        for _ in range(2):
            response = self._webhook("payment.captured", session.razorpay_order_id, session.amount_paise)
            self.assertEqual(response.status_code, 200, response.data)
        order = Order.objects.get()
        recipient = order.recipients.get()
        self.assertEqual((recipient.review_business_name, recipient.review_url), ("", ""))
        self.owner(order)
        self.assertEqual(self.save_destination(recipient.pk)["google_review_url"], DESTINATION)

    def test_invalid_group_and_unsafe_target_fail_closed_without_affecting_legacy(self):
        _, order = self.pay(self.payload())
        self.assertEqual(self.assign(order, [{"recipient_id": row.pk, "new_card": {}} for row in order.recipients.all()]).status_code, 200)
        owner = self.owner(order)
        anchor = order.recipients.first()
        self.save_destination(anchor.pk)
        bad = self.client.patch(reverse("customer-google-review"), {"group_id": str(anchor.pk), "google_review_url": "https://evil.example/"}, format="json")
        self.assertEqual(bad.status_code, 400)
        anchor.refresh_from_db()
        self.assertEqual(anchor.review_url, DESTINATION)
        # A corrupt slot cannot borrow a valid owner's legacy destination.
        row = order.recipients.last()
        card = row.assigned_card
        NfcCard.objects.filter(pk=card.pk).update(status="ACTIVE")
        row.user = make_user(email="different-owner@example.com")
        row.save(update_fields=["user"])
        self.assertEqual(self.client.get(reverse("nfc-cards-resolve", args=[card.uid])).status_code, 404)


class ReviewMigrationTests(TransactionTestCase):
    def test_existing_review_destination_is_copied_only_to_canonical_anchor(self):
        # Exercise the actual data migration against isolated test records.
        from django.apps import apps
        from profiles.models import Profile
        from orders.models import OrderItem
        owner = make_user(email="migration-owner@example.com")
        profile = Profile.ensure_for_user(owner)
        profile.google_review_url = DESTINATION
        profile.google_review_business_name = "Existing business"
        profile.save()
        order = Order.objects.create(customer=owner, amount="100", payment_method="DUMMY", payment_status="PAID")
        OrderItem.objects.create(order=order, product_id="REVIEW", name="Review", card_type="REVIEW", qty=3, price="10", color="White", profile_configuration="SHARED")
        for _ in range(3):
            OrderRecipient.objects.create(order=order, user=owner, profile=profile, card_type="REVIEW", name="Owner", email=owner.email, profile_configuration="SHARED", shared_group="0")
        with connection.schema_editor() as editor:
            import_module("orders.migrations.0023_review_group_settings").preserve_review_destinations(apps, editor)
        rows = list(order.recipients.order_by("pk"))
        self.assertEqual((rows[0].review_business_name, rows[0].review_url), ("Existing business", DESTINATION))
        self.assertEqual([row.review_url for row in rows[1:]], ["", ""])
        profile.refresh_from_db()
        self.assertEqual(profile.google_review_url, DESTINATION)
