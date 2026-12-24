from datetime import timedelta
from unittest import mock
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APITestCase
from orders.models import Order, RecipientEmailAllocation, RecipientEmailReservation
from payments.models import CheckoutSession
from payments.services import mark_failed
from payments import razorpay
from payments import test_multi_recipient as fixtures


@override_settings(**fixtures.MultiRecipientPaymentTests._overridden_settings)
class ReservationLifecycleTests(APITestCase):
    setUp = fixtures.MultiRecipientPaymentTests.setUp
    _fake_create_order = fixtures.MultiRecipientPaymentTests._fake_create_order
    _email_token = fixtures.MultiRecipientPaymentTests._email_token
    _with_token = fixtures.MultiRecipientPaymentTests._with_token
    _checkout = fixtures.MultiRecipientPaymentTests._checkout

    def checkout(self, provider="dummy"):
        return self._checkout({**fixtures._guest_payload(), "provider": provider,
                               "recipients": [fixtures.recipient(email="reserved@example.com")]})

    def availability(self, checkout=None):
        body = {"email": "reserved@example.com", "buyer_email": fixtures._guest_payload()["contact"]["email"]}
        if checkout:
            body.update(checkout_id=checkout["checkout_id"], checkout_token=checkout["checkout_token"])
        return self.client.post(reverse("recipient-email-availability"), body, format="json")

    def cancel(self, checkout):
        return self.client.post(reverse("checkout-cancel"), {
            "checkout_id": checkout["checkout_id"], "checkout_token": checkout["checkout_token"],
        }, format="json")

    def test_repeated_cancel_releases_only_hold_and_preserves_history(self):
        for _ in range(3):
            checkout = self.checkout()
            self.assertFalse(self.availability().data["data"]["available"])
            self.assertEqual(self.availability().data["data"]["reason"], "reserved")
            self.assertTrue(self.availability(checkout).data["data"]["available"])
            self.assertEqual(Order.objects.count(), 0)
            response = self.cancel(checkout)
            self.assertTrue(response.data["data"]["released"], response.data)
            self.assertTrue(self.availability().data["data"]["available"])
            self.assertEqual(RecipientEmailReservation.objects.count(), 0)
            self.assertTrue(RecipientEmailAllocation.objects.filter(normalized_email="reserved@example.com").exists())
        self.assertEqual(CheckoutSession.objects.filter(status="FAILED").count(), 3)

    def test_invalid_capability_cannot_cancel_or_ignore_another_hold(self):
        checkout = self.checkout()
        forged = {**checkout, "checkout_token": "forged"}
        self.assertEqual(self.cancel(forged).status_code, 403)
        self.assertEqual(self.availability(forged).status_code, 403)
        self.assertFalse(self.availability().data["data"]["available"])

    @override_settings(CHECKOUT_RESERVATION_SECONDS=60)
    def test_abandoned_test_checkout_expires_and_late_confirm_is_rejected(self):
        checkout = self.checkout()
        CheckoutSession.objects.filter(public_id=checkout["checkout_id"]).update(created_at=timezone.now() - timedelta(seconds=61))
        self.assertTrue(self.availability().data["data"]["available"])
        self.assertEqual(RecipientEmailReservation.objects.count(), 0)
        response = self.client.post(reverse("dummy-payment-confirm"), {"checkout_id": checkout["checkout_id"], "amount": checkout["amount"]}, format="json")
        self.assertEqual(response.status_code, 409)
        self.assertEqual(Order.objects.count(), 0)

    def test_paid_allocation_cannot_be_released_and_confirm_is_idempotent(self):
        checkout = self.checkout()
        body = {"checkout_id": checkout["checkout_id"], "amount": checkout["amount"]}
        first = self.client.post(reverse("dummy-payment-confirm"), body, format="json")
        second = self.client.post(reverse("dummy-payment-confirm"), body, format="json")
        self.assertEqual(first.status_code, 200, first.data)
        self.assertEqual(first.data["data"]["order_id"], second.data["data"]["order_id"])
        self.assertEqual(Order.objects.count(), 1)
        self.assertFalse(self.cancel(checkout).data["data"]["released"])
        self.assertFalse(self.availability(checkout).data["data"]["available"])
        self.assertEqual(self.availability().data["data"]["reason"], "allocated")

    def test_uncertain_gateway_cancellation_and_failure_keep_reservations(self):
        checkout = self.checkout("razorpay")
        with mock.patch("payments.razorpay.checkout_state", return_value={"captured": None, "terminal": False}):
            response = self.cancel(checkout)
            self.assertEqual(response.data["data"]["status"], "PENDING")
            mark_failed(checkout["razorpay_order_id"])
        self.assertEqual(RecipientEmailReservation.objects.count(), 1)
        self.assertFalse(self.availability().data["data"]["available"])

    def test_captured_gateway_payment_is_reconciled_instead_of_released(self):
        checkout = self.checkout("razorpay")
        with mock.patch("payments.razorpay.checkout_state", return_value={"captured": {
            "id": "pay_captured", "amount": checkout["amount"], "currency": checkout["currency"]}, "terminal": False}):
            response = self.cancel(checkout)
        self.assertEqual(response.data["data"]["status"], "FULFILLED", response.data)
        self.assertFalse(response.data["data"]["released"])
        self.assertEqual(Order.objects.count(), 1)

    def test_gateway_timeout_keeps_hold_and_paid_failure_callback_is_noop(self):
        checkout = self.checkout("razorpay")
        with mock.patch("payments.razorpay.checkout_state", side_effect=razorpay.RazorpayError("timeout")):
            self.assertEqual(self.cancel(checkout).status_code, 503)
        self.assertEqual(RecipientEmailReservation.objects.count(), 1)
        with mock.patch("payments.razorpay.checkout_state", return_value={"captured": {
            "id": "pay_captured", "amount": checkout["amount"], "currency": checkout["currency"]}, "terminal": False}):
            self.cancel(checkout)
        mark_failed(checkout["razorpay_order_id"])
        self.assertEqual(CheckoutSession.objects.get(public_id=checkout["checkout_id"]).status, "FULFILLED")
        self.assertFalse(self.availability().data["data"]["available"])

    def test_mixed_order_cancel_keeps_another_checkouts_reservation(self):
        payload = fixtures._guest_payload()
        payload["provider"] = "dummy"
        payload["items"].append({"product_id": "PRD-NEXORA-GOOGLE-REVIEW", "qty": 1})
        payload["recipients"] = [fixtures.recipient(email="mixed@example.com"), {**fixtures.recipient(email="mixed@example.com"), **fixtures.REVIEW_DETAILS}]
        mixed = self._checkout(payload)
        other = self.checkout()
        self.assertEqual(RecipientEmailReservation.objects.count(), 3)
        self.assertTrue(self.cancel(mixed).data["data"]["released"])
        self.assertEqual(list(RecipientEmailReservation.objects.values_list("checkout_session_id", flat=True)), [CheckoutSession.objects.get(public_id=other["checkout_id"]).public_id])

    def test_shared_review_repeat_preserves_product_rules(self):
        payload = fixtures._guest_payload()
        owner = payload["contact"]["email"]
        payload.update(provider="dummy", items=[{"product_id": "PRD-NEXORA-GOOGLE-REVIEW", "qty": 2, "profile_configuration": "SHARED"}], recipients=[{**fixtures.recipient(email=owner), **fixtures.REVIEW_DETAILS}])
        for _ in range(2):
            checkout = self._checkout(payload)
            response = self.client.post(reverse("dummy-payment-confirm"), {"checkout_id": checkout["checkout_id"], "amount": checkout["amount"]}, format="json")
            self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(Order.objects.count(), 2)
