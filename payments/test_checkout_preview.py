from datetime import timedelta
from unittest import mock
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APITestCase
from orders.models import Order, RecipientEmailAllocation, RecipientEmailReservation
from payments.models import CheckoutSession
from payments.services import CheckoutError
from payments import test_multi_recipient as fixtures
from django.test import TransactionTestCase
from django.db import close_old_connections
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from common.test_utils import patch_pincode_directory
from payments.services import create_checkout_session, confirm_dummy_payment
from website_content.models import OrderCardProduct


@override_settings(**fixtures.MultiRecipientPaymentTests._overridden_settings)
class CheckoutPreviewTests(APITestCase):
    setUp = fixtures.MultiRecipientPaymentTests.setUp
    _fake_create_order = fixtures.MultiRecipientPaymentTests._fake_create_order
    _email_token = fixtures.MultiRecipientPaymentTests._email_token
    _with_token = fixtures.MultiRecipientPaymentTests._with_token
    _checkout = fixtures.MultiRecipientPaymentTests._checkout

    def preview(self, provider="dummy"):
        return self._checkout({**fixtures._guest_payload(), "provider": provider, "preview": True,
                               "recipients": [fixtures.recipient(email="preview@example.com")]})

    def confirm(self, checkout):
        return self.client.post(reverse("dummy-payment-confirm"), {"checkout_id": checkout["checkout_id"], "amount": checkout["amount"]}, format="json")

    def test_opening_and_cancelling_summary_never_reserves_email(self):
        for _ in range(5):
            checkout = self.preview()
            self.assertEqual(Order.objects.count(), 0)
            self.assertEqual(RecipientEmailAllocation.objects.count(), 0)
            self.assertEqual(RecipientEmailReservation.objects.count(), 0)
            result = self.client.post(reverse("checkout-cancel"), {"checkout_id": checkout["checkout_id"], "checkout_token": checkout["checkout_token"]}, format="json")
            self.assertEqual(result.status_code, 200, result.data)
            self.assertTrue(result.data["data"]["released"])
            available = self.client.post(reverse("recipient-email-availability"), {"email": "preview@example.com"}, format="json")
            self.assertTrue(available.data["data"]["available"])

    def test_two_summaries_are_allowed_but_only_one_independent_profile_can_be_paid(self):
        first, second = self.preview(), self.preview()
        self.assertEqual(RecipientEmailReservation.objects.count(), 0)
        response = self.confirm(first)
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(self.confirm(first).data["data"]["order_id"], response.data["data"]["order_id"])
        self.assertIn(self.confirm(second).status_code, (400, 409))
        self.assertEqual(Order.objects.count(), 1)
        self.assertEqual(RecipientEmailAllocation.objects.count(), 1)
        self.assertEqual(RecipientEmailReservation.objects.count(), 0)

    def test_reservation_is_acquired_before_fulfillment_and_rolled_back_on_failure(self):
        checkout = self.preview()
        def fail(session, **kwargs):
            self.assertTrue(RecipientEmailReservation.objects.filter(checkout_session_id=session.public_id).exists())
            raise CheckoutError("Test payment failed", status=409)
        with mock.patch("payments.services._fulfill", side_effect=fail):
            self.assertEqual(self.confirm(checkout).status_code, 409)
        self.assertEqual(RecipientEmailReservation.objects.count(), 0)
        self.assertEqual(RecipientEmailAllocation.objects.count(), 0)
        self.assertEqual(Order.objects.count(), 0)
        self.assertEqual(self.confirm(checkout).status_code, 200)

    def test_preview_flag_does_not_defer_real_gateway_reservations(self):
        checkout = self.preview("razorpay")
        self.assertTrue(RecipientEmailReservation.objects.filter(checkout_session_id=checkout["checkout_id"]).exists())

    @override_settings(CHECKOUT_RESERVATION_SECONDS=60)
    def test_expired_preview_cannot_finalize_payment(self):
        checkout = self.preview()
        CheckoutSession.objects.filter(public_id=checkout["checkout_id"]).update(created_at=timezone.now() - timedelta(seconds=61))
        self.assertEqual(self.confirm(checkout).status_code, 409)
        self.assertEqual(Order.objects.count(), 0)


@override_settings(DUMMY_PAYMENTS_ENABLED=True, ONBOARDING_EMAIL_SYNC=True)
class PreviewConcurrencyTests(TransactionTestCase):
    def setUp(self):
        patch_pincode_directory(self)
        OrderCardProduct.objects.update_or_create(slug="custom", defaults={"name":"Custom", "price":"500", "card_type":"CUSTOM", "is_active":True, "is_published":True})

    def preview(self, email):
        with mock.patch("payments.services.verification.check_token", return_value=True):
            return create_checkout_session(
                contact={"full_name":"Test Buyer", "email":email, "phone":"9876543210"},
                address={"address_line1":"12 Main Road", "address_line2":"", "landmark":"", "locality":"", "city":"Hyderabad", "district":"Hyderabad", "state":"Telangana", "country":"India", "pincode":"500001"},
                items=[{"product_id":"PRD-NEXORA-CUSTOM", "qty":1}],
                recipients=[{"full_name":"Test Owner", "email":"owner@example.com", "phone":"9876543211"}],
                email_token="fixture", provider="DUMMY", defer_reservation=True,
            )

    def concurrent_confirm(self, ids):
        start = Barrier(2)
        def confirm(checkout_id):
            close_old_connections()
            try:
                start.wait(timeout=5)
                session, _ = confirm_dummy_payment(checkout_id)
                return session.order_id
            except CheckoutError:
                return None
            finally:
                close_old_connections()
        with ThreadPoolExecutor(2) as pool:
            return list(pool.map(confirm, ids))

    def test_competing_previews_can_only_finalize_one_independent_profile(self):
        first, second = self.preview("one@example.com"), self.preview("two@example.com")
        self.assertEqual(RecipientEmailReservation.objects.count(), 0)
        orders = self.concurrent_confirm([first.public_id, second.public_id])
        self.assertEqual(sum(order is not None for order in orders), 1)
        self.assertEqual(Order.objects.count(), 1)
        self.assertEqual(RecipientEmailAllocation.objects.count(), 1)
        self.assertEqual(RecipientEmailReservation.objects.count(), 0)

    def test_duplicate_confirmation_callbacks_return_the_same_order(self):
        checkout = self.preview("buyer@example.com")
        orders = self.concurrent_confirm([checkout.public_id, checkout.public_id])
        self.assertIsNotNone(orders[0])
        self.assertEqual(orders[0], orders[1])
        self.assertEqual(Order.objects.count(), 1)
