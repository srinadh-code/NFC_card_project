from unittest.mock import patch

from django.test import override_settings
from django.urls import reverse
from rest_framework.test import APITestCase

from common.test_utils import make_user
from customer_management.customer_cart.models import Cart, CartItem
from customer_management.customer_cart.services import add_item
from orders.models import Order, RepeatPurchaseConsent
from payments.models import CheckoutSession
from payments.services import confirm_dummy_payment
from payments import test_repeat_purchases as repeat_fixtures


@override_settings(**repeat_fixtures.RepeatPurchaseTests._overridden_settings)
class IsolatedRepeatCheckoutTests(APITestCase):
    # The established fixtures create an actual paid profile and address.
    _fake_create_order = repeat_fixtures.RepeatPurchaseTests._fake_create_order
    _email_token = repeat_fixtures.RepeatPurchaseTests._email_token
    _with_token = repeat_fixtures.RepeatPurchaseTests._with_token
    _checkout = repeat_fixtures.RepeatPurchaseTests._checkout
    _verify = repeat_fixtures.RepeatPurchaseTests._verify
    _webhook = repeat_fixtures.RepeatPurchaseTests._webhook
    payload = repeat_fixtures.RepeatPurchaseTests.payload
    pay = repeat_fixtures.RepeatPurchaseTests.pay
    allow = repeat_fixtures.RepeatPurchaseTests.allow

    def setUp(self):
        repeat_fixtures.RepeatPurchaseTests.setUp(self)
        self.allow()
        for product, card_type in (("PRD-NEXORA-CUSTOM", "CUSTOM"), ("PRD-NEXORA-GOOGLE-REVIEW", "REVIEW")):
            add_item(self.buyer, dict(product_id=product, card_type=card_type, name="ignored", color_name="Black", qty=1))
        self.original_cart = self.cart_snapshot()
        self.selection = dict(source_id=self.source.pk, product_id="PRD-NEXORA-CUSTOM", qty=1)

    def cart_snapshot(self):
        return (list(Cart.objects.filter(customer=self.buyer).values()),
                list(CartItem.objects.filter(cart__customer=self.buyer).order_by("pk").values()))

    def quote(self, selection=None):
        return self.client.post(reverse("existing-profile-quote"), selection or self.selection, format="json")

    def checkout(self, selection=None, **kwargs):
        return self.client.post(reverse("razorpay-checkout"), {
            "address_id": self.buyer.addresses.first().pk, "provider": "dummy", "preview": True,
            "recipients": [{}], "existing_profile_purchase": selection or self.selection, **kwargs,
        }, format="json")

    def test_selection_and_quote_exclude_normal_cart_and_make_no_writes(self):
        eligible = self.client.get(reverse("repeat-purchase-orders")).data["data"]
        self.assertEqual(len(eligible), 1)
        self.assertNotIn("items", eligible[0])
        response = self.quote()
        self.assertEqual(response.status_code, 200, response.content)
        cart = response.data["data"]["cart"]
        self.assertEqual(len(cart["items"]), 1)
        self.assertEqual(cart["items"][0]["repeat_source_id"], self.source.pk)
        self.assertEqual(cart["items"][0]["qty"], 1)
        self.assertEqual(self.cart_snapshot(), self.original_cart)
        self.assertEqual(CheckoutSession.objects.count(), 1)  # Original paid fixture only.

    def test_payment_uses_only_selected_line_and_preserves_cart_with_idempotent_retry(self):
        quote = self.quote().data["data"]["cart"]
        response = self.checkout(items=[{"product_id": "PRD-NEXORA-GOOGLE-REVIEW", "qty": 10}], amount=1)
        self.assertEqual(response.status_code, 201, response.content)
        session = CheckoutSession.objects.get(public_id=response.data["data"]["checkout_id"])
        self.assertEqual(len(session.lines), 1)
        self.assertEqual(session.lines[0]["qty"], 1)
        self.assertEqual(session.amount, quote["total"])
        paid, _ = confirm_dummy_payment(session.public_id)
        self.assertEqual(paid.order.items.count(), 1)
        self.assertEqual(paid.order.items.get().repeat_source_id, self.source.pk)
        self.assertEqual(paid.order.recipients.get().profile_id, self.source.profile_id)
        self.assertEqual(self.cart_snapshot(), self.original_cart)
        retry, _ = confirm_dummy_payment(session.public_id)
        self.assertEqual(retry.order_id, paid.order_id)
        self.assertEqual(self.cart_snapshot(), self.original_cart)
        self.assertEqual(len(self.client.get(reverse("customer-cart")).data["data"]["items"]), 2)

    def test_cancel_and_retry_do_not_write_to_cart(self):
        from payments.reservations import checkout_token
        for _ in range(3):
            response = self.checkout()
            self.assertEqual(response.status_code, 201, response.content)
            session = CheckoutSession.objects.get(public_id=response.data["data"]["checkout_id"])
            result = self.client.post(reverse("checkout-cancel"), {"checkout_id": str(session.public_id), "checkout_token": checkout_token(session)}, format="json")
            self.assertEqual(result.status_code, 200, result.content)
            self.assertTrue(result.data["data"]["released"])
        self.assertEqual(self.cart_snapshot(), self.original_cart)
        self.assertEqual(Order.objects.count(), 1)

    def test_unauthorized_and_revoked_sources_rejected_at_quote_checkout_and_payment(self):
        session_response = self.checkout()
        self.client.force_authenticate(make_user("unauthorized@example.com"))
        self.assertEqual(self.client.get(reverse("repeat-purchase-orders")).data["data"], [])
        self.assertEqual(self.quote().status_code, 400)
        # A different customer cannot use the purchaser's address either.
        self.assertEqual(self.checkout().status_code, 400)
        self.client.force_authenticate(self.buyer)
        RepeatPurchaseConsent.objects.filter(source_order=self.original, profile=self.source.profile).delete()
        self.assertEqual(self.quote().status_code, 400)
        self.assertEqual(self.checkout().status_code, 400)
        from payments.services import CheckoutError
        with self.assertRaises(CheckoutError):
            confirm_dummy_payment(session_response.data["data"]["checkout_id"])
        self.assertEqual(self.cart_snapshot(), self.original_cart)

    def test_cod_selection_also_preserves_cart(self):
        response = self.client.post(reverse("my-orders"), {
            "address_id": self.buyer.addresses.first().pk, "payment_method": "COD",
            "idempotency_key": "isolated-repeat-cod", "recipients": [{}],
            "existing_profile_purchase": self.selection,
        }, format="json")
        self.assertEqual(response.status_code, 201, response.content)
        order = Order.objects.get(pk=response.data["data"]["id"])
        self.assertEqual(order.items.count(), 1)
        self.assertEqual(order.items.get().repeat_source_id, self.source.pk)
        self.assertEqual(self.cart_snapshot(), self.original_cart)

    def test_invalid_selection_and_review_product_fail_without_cart_fallback(self):
        for change in ({"source_id": 999999}, {"qty": 0}, {"qty": 11}, {"qty": 1.5},
                       {"product_id": "PRD-NEXORA-GOOGLE-REVIEW"}, {"product_id": "missing"}, {"promo_code": "invalid"}):
            selection = {**self.selection, **change}
            self.assertEqual(self.quote(selection).status_code, 400, change)
            self.assertEqual(self.checkout(selection).status_code, 400, change)
        self.assertEqual(self.cart_snapshot(), self.original_cart)

    def test_missing_or_malformed_selection_cannot_fall_back_to_normal_cart(self):
        for selection in (None, [], {}, "invalid"):
            response = self.client.post(reverse("razorpay-checkout"), {
                "address_id": self.buyer.addresses.first().pk, "provider": "dummy",
                "recipients": [{}], "existing_profile_purchase": selection,
            }, format="json")
            self.assertEqual(response.status_code, 400, response.content)
        self.assertEqual(self.cart_snapshot(), self.original_cart)

    def test_switching_between_authorized_profiles_does_not_import_or_accumulate_items(self):
        self.client.force_authenticate(None)
        _, second_order = self.pay(self.payload(1, self.buyer.email, "second@example.com"))
        second = second_order.recipients.get()
        RepeatPurchaseConsent.objects.create(source_order=second_order, profile=second.profile)
        self.client.force_authenticate(self.buyer)
        for source_id, qty in ((self.source.pk, 1), (second.pk, 2), (self.source.pk, 1)):
            selection = {**self.selection, "source_id": source_id, "qty": qty}
            response = self.quote(selection)
            self.assertEqual(response.status_code, 200, response.content)
            items = response.data["data"]["cart"]["items"]
            self.assertEqual([(item["repeat_source_id"], item["qty"]) for item in items], [(source_id, qty)])
            checkout = self.checkout(selection)
            self.assertEqual(checkout.status_code, 201, checkout.content)
            session = CheckoutSession.objects.get(public_id=checkout.data["data"]["checkout_id"])
            self.assertEqual([(line["repeat_source_id"], line["qty"]) for line in session.lines], [(source_id, qty)])
        self.assertEqual(self.cart_snapshot(), self.original_cart)

    def test_real_gateway_order_uses_only_selected_amount(self):
        with patch("payments.razorpay.create_order", side_effect=self._fake_create_order) as gateway:
            response = self.checkout(provider="razorpay")
        self.assertEqual(response.status_code, 201, response.content)
        session = CheckoutSession.objects.get(public_id=response.data["data"]["checkout_id"])
        self.assertEqual(gateway.call_args.args[0], session.amount_paise)
        self.assertEqual(len(session.lines), 1)
        self.assertEqual(session.lines[0]["qty"], 1)
        self.assertEqual(self.cart_snapshot(), self.original_cart)
