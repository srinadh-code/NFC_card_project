"""Reproduce the admin screenshot using a fresh checkout, without local data changes."""
from django.urls import reverse
from orders.models import Order
from payments import test_dummy_activation as fixtures
from django.test import override_settings
from rest_framework.test import APITestCase


@override_settings(DUMMY_PAYMENTS_ENABLED=True, RAZORPAY_KEY_ID="", RAZORPAY_KEY_SECRET="",
                   ONBOARDING_EMAIL_SYNC=True, BREVO_API_KEY="",
                   EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class FreshCheckoutOrderNumberTests(APITestCase):
    setUp = fixtures.DummyPaymentActivationTests.setUp
    _buy = fixtures.DummyPaymentActivationTests._buy
    _start = fixtures.DummyPaymentActivationTests._start
    _email_token = fixtures.DummyPaymentActivationTests._email_token
    _confirm = fixtures.DummyPaymentActivationTests._confirm
    _as_admin = fixtures.DummyPaymentActivationTests._as_admin

    def test_fresh_guest_checkout_returns_vrg_in_payment_and_admin_api(self):
        checkout, paid = self._buy(email='fresh.sequence@example.com')
        order = Order.objects.get(pk=paid['order_id'])
        self.assertRegex(order.order_number, r'^VRG-\d{4}-\d{6}$')
        self.assertEqual(paid['order_number'], order.order_number)
        self._as_admin()
        response = self.client.get(reverse('admin-orders'), {'search': order.order_number})
        self.assertEqual(response.status_code, 200, response.data)
        self.assertIn(order.order_number, str(response.data))
        detail = self.client.get(reverse('admin-order-detail', args=[order.pk]))
        self.assertEqual(detail.status_code, 200, detail.data)
        self.assertEqual(detail.data['data']['order_number'], order.order_number)
        self.client.force_authenticate(None)
        retried = self._confirm(checkout)
        self.assertEqual(retried.status_code, 200, retried.data)
        self.assertEqual(retried.data['data']['order_number'], order.order_number)
        self.assertEqual(Order.objects.count(), 1)
        print(f'FRESH CHECKOUT VERIFIED: payment/admin/detail/retry = {order.order_number}')
