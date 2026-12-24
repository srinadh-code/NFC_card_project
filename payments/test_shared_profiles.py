"""Shared groups exercise the existing payment, onboarding and inventory services."""
from django.core import mail
from django.core.cache import cache
from django.test import override_settings
from django.urls import reverse
from rest_framework.test import APITestCase

from accounts.models import User
from admin_api.orders.services import assign_card_to_order, apply_status_transition
from common.test_utils import make_user
from customer_management.customer_cart.models import Cart, CartItem
from customer_management.customer_cart.services import add_item, update_item_quantity
from nfc_cards.models import NfcCard
from orders.models import Order, RecipientEmailAllocation
from payments import tests as fixtures
from payments.services import CheckoutError, checkout_product_slots, validate_recipients


@override_settings(RAZORPAY_KEY_ID="rzp_test_key", RAZORPAY_KEY_SECRET=fixtures.KEY_SECRET,
                   RAZORPAY_WEBHOOK_SECRET=fixtures.WEBHOOK_SECRET, ONBOARDING_EMAIL_SYNC=True,
                   BREVO_API_KEY="", EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
                   DUMMY_PAYMENTS_ENABLED=False)
class SharedProfileTests(APITestCase):
    _fake_create_order = fixtures.RazorpayOnboardingTests._fake_create_order
    _email_token = fixtures.RazorpayOnboardingTests._email_token
    _with_token = fixtures.RazorpayOnboardingTests._with_token
    _checkout = fixtures.RazorpayOnboardingTests._checkout
    _verify = fixtures.RazorpayOnboardingTests._verify
    _webhook = fixtures.RazorpayOnboardingTests._webhook

    def setUp(self):
        cache.clear()
        fixtures.RazorpayOnboardingTests.setUp(self)

    def payload(self, qty=3, buyer="buyer@example.com", recipient="manager@example.com"):
        payload = fixtures._guest_payload(email=buyer, qty=qty)
        payload["items"][0]["profile_configuration"] = "SHARED"
        payload["recipients"] = [{"full_name": "Company Manager", "email": recipient, "phone": "9876543210"}]
        return payload

    def pay(self, payload):
        checkout = self._checkout(payload)
        response = self._verify(checkout, payment_id=f"pay_{self._order_seq}")
        self.assertEqual(response.status_code, 200, response.content)
        return checkout, Order.objects.get(pk=response.data["data"]["order_id"])

    def test_shared_quantities_one_account_profile_and_claim_with_idempotent_payment(self):
        for qty in (1, 3, 5, 10):
            cache.clear()
            with self.subTest(qty=qty):
                checkout, order = self.pay(self.payload(qty, f"buyer{qty}@example.com", f"manager{qty}@example.com"))
                self.assertEqual(order.items.get().profile_configuration, "SHARED")
                self.assertEqual(order.recipients.count(), qty)
                self.assertEqual(len(set(order.recipients.values_list("user_id", flat=True))), 1)
                self.assertEqual(len(set(order.recipients.values_list("profile_id", flat=True))), 1)
                self.assertEqual(len(set(order.recipients.values_list("email_allocation_id", flat=True))), 1)
                self.assertFalse(order.recipients.filter(user=order.customer).exists())
                self.assertEqual(NfcCard.objects.count(), 0)
                before = (Order.objects.count(), User.objects.count(), len(mail.outbox))
                self._verify(checkout, payment_id=f"pay_{self._order_seq}")
                self._webhook("payment.captured", checkout["razorpay_order_id"], checkout["amount"], payment_id=f"pay_{self._order_seq}")
                self.assertEqual((Order.objects.count(), User.objects.count(), len(mail.outbox)), before)
                mail.outbox.clear()
                apply_status_transition(order, "PROCESSING")
                self.assertEqual(len(mail.outbox), 1)
                apply_status_transition(order, "PROCESSING")
                self.assertEqual(len(mail.outbox), 1)

    def test_existing_profile_additions_require_verified_self_ownership(self):
        _, first = self.pay(self.payload())
        manager = first.recipients.first().user
        original_password = manager.password
        original_name = manager.full_name
        cache.clear()
        attack = self._with_token(self.payload(buyer="attacker@example.com"))
        response = self.client.post(reverse("razorpay-checkout"), attack, format="json")
        self.assertEqual(response.status_code, 400)
        cache.clear()
        _, second = self.pay(self.payload(5, buyer=manager.email))
        self.assertEqual(second.recipients.first().user_id, manager.pk)
        manager.refresh_from_db()
        self.assertEqual((manager.password, manager.full_name), (original_password, original_name))
        self.assertEqual(RecipientEmailAllocation.objects.filter(normalized_email=manager.email).count(), 1)

    def test_inventory_assignment_and_independent_activation(self):
        _, order = self.pay(self.payload())
        rows = list(order.recipients.all())
        cards = []
        for index, row in enumerate(rows):
            card = NfcCard.objects.create(uid=f"SHARED{index}", serial_number=f"SHARED{index}")
            assign_card_to_order(order, card, recipient_id=row.pk)
            card.refresh_from_db()
            self.assertEqual(card.user_id, rows[0].user_id)
            cards.append(card)
        extra = NfcCard.objects.create(uid="EXTRA", serial_number="EXTRA")
        with self.assertRaises(ValueError):
            assign_card_to_order(order, extra, recipient_id=rows[0].pk)
        self.client.force_authenticate(rows[0].user)
        for card in cards:
            response = self.client.post(reverse("nfc-cards-activate-assigned", args=[card.pk]), {}, format="json")
            self.assertEqual(response.status_code, 200, response.content)
        response = self.client.post(reverse("nfc-deactivate"), {"uid": cards[0].uid}, format="json")
        self.assertEqual(response.status_code, 200)
        cards[1].refresh_from_db()
        self.assertEqual(cards[1].status, "ACTIVE")
        self.assertEqual(self.client.get(reverse("nfc-cards-mine")).data["data"].__len__(), 3)
        profile = rows[0].profile
        profile.profile_public = True
        profile.save()
        for card in cards[1:]:
            response = self.client.get(reverse("nfc-cards-resolve", args=[card.uid]))
            self.assertEqual(response.status_code, 200, response.content)
            self.assertEqual(response.data["data"]["redirect_url"], profile.public_url_path)
        self.assertEqual(self.client.get(reverse("nfc-cards-resolve", args=[cards[0].uid])).status_code, 404)
        response = self.client.post(reverse("nfc-cards-activate"), {"uid": cards[0].uid}, format="json")
        self.assertEqual(response.status_code, 200)
        profile.username = "updated-company-profile"
        profile.save(update_fields=["username"])
        for card in cards:
            response = self.client.get(reverse("nfc-cards-resolve", args=[card.uid]))
            self.assertEqual(response.data["data"]["redirect_url"], profile.public_url_path)

    def test_mixed_groups_and_individual_email_restrictions(self):
        payload = self.payload(3)
        payload["items"] += [{"product_id": "PRD-NEXORA-CUSTOM", "qty": 1},
                             {"product_id": "PRD-NEXORA-GOOGLE-REVIEW", "qty": 1}]
        payload["recipients"] += [{"full_name": "Individual Owner", "email": "individual@example.com", "phone": "9876543210"},
                                  {"full_name": "Review Owner", "email": "manager@example.com", "phone": "9876543210", **fixtures.REVIEW_DETAILS}]
        _, order = self.pay(payload)
        self.assertEqual(order.recipients.count(), 5)
        self.assertEqual(order.recipients.filter(profile_configuration="SHARED").count(), 3)
        slots = checkout_product_slots([{"product_id": "PRD-NEXORA-CUSTOM", "card_type": "CUSTOM", "qty": 1}])
        with self.assertRaises(CheckoutError):
            validate_recipients([payload["recipients"][0]], 1, "manager@example.com", product_slots=slots)

    def test_cart_modes_remain_separate_and_preserved_by_updates(self):
        buyer = make_user(email="cart@example.com")
        base = dict(product_id="PRD-NEXORA-CUSTOM", card_type="CUSTOM", name="ignored", color_name="Black", qty=1)
        individual = add_item(buyer, base)
        shared = add_item(buyer, {**base, "qty": 3, "profile_configuration": "SHARED"})
        self.assertNotEqual(individual.pk, shared.pk)
        self.assertEqual(Cart.objects.get(customer=buyer).items.count(), 2)
        update_item_quantity(shared, 5)
        shared.refresh_from_db()
        self.assertEqual((shared.qty, shared.profile_configuration), (5, "SHARED"))

    def test_unsupported_product_and_excess_quantity_are_rejected(self):
        for lines in ([dict(product_id="unsupported", card_type="UNSUPPORTED", qty=3, profile_configuration="SHARED")],
                      [dict(product_id="custom", card_type="CUSTOM", qty=11, profile_configuration="SHARED")]):
            with self.assertRaises(CheckoutError):
                checkout_product_slots(lines)

    @override_settings(DUMMY_PAYMENTS_ENABLED=True)
    def test_shared_reservation_blocks_competing_checkout_until_cancelled(self):
        checkout = self._checkout({**self.payload(), "provider": "dummy"})
        cache.clear()
        response = self.client.post(reverse("razorpay-checkout"), self._with_token(self.payload(buyer="other@example.com")), format="json")
        self.assertEqual(response.status_code, 400)
        from payments.services import cancel_checkout_session
        cancel_checkout_session(checkout["checkout_id"])
        cache.clear()
        self.pay(self.payload(buyer="other@example.com"))

    @override_settings(DUMMY_PAYMENTS_ENABLED=True)
    def test_authenticated_dummy_checkout_and_cod_keep_all_shared_slots(self):
        from orders.tests import _make_address
        from payments.services import create_checkout_session, confirm_dummy_payment
        buyer = make_user(email="signedin@example.com")
        address = _make_address(buyer)
        recipient = self.payload()["recipients"]
        for method in ("dummy", "cod"):
            add_item(buyer, dict(product_id="PRD-NEXORA-CUSTOM", card_type="CUSTOM", name="ignored",
                                color_name="Black", qty=5, profile_configuration="SHARED"))
            if method == "dummy":
                session = create_checkout_session(customer=buyer, address_id=address.pk,
                                                  recipients=recipient, provider="DUMMY")
                session, _ = confirm_dummy_payment(session.public_id)
                order = session.order
                again, created = confirm_dummy_payment(session.public_id)
                self.assertFalse(created)
                self.assertEqual(again.order_id, order.pk)
                self.assertFalse(CartItem.objects.filter(cart__customer=buyer).exists())
            else:
                recipient = [{**recipient[0], "email": "cod-manager@example.com"}]
                self.client.force_authenticate(buyer)
                payload = dict(address_id=address.pk, payment_method="COD", recipients=recipient,
                               idempotency_key="shared-cod")
                response = self.client.post(reverse("my-orders"), payload, format="json")
                self.assertEqual(response.status_code, 201, response.content)
                order = Order.objects.get(pk=response.data["data"]["id"])
                again = self.client.post(reverse("my-orders"), payload, format="json")
                self.assertEqual(again.status_code, 200)
            self.assertEqual(order.items.get().profile_configuration, "SHARED")
            self.assertEqual(order.recipients.count(), 5)
            self.assertEqual(order.recipients.values("email_allocation_id").distinct().count(), 1)
