from django.test import TestCase, override_settings
from django.db import transaction
from unittest.mock import patch
from datetime import datetime, timezone
from .models import generate_order_number, OrderNumberSequence


class SequentialNumberTests(TestCase):
    @override_settings(TIME_ZONE='Asia/Kolkata')
    def test_sequence_and_business_year(self):
        with patch('django.utils.timezone.now', return_value=datetime(2026, 12, 31, 18, 29, tzinfo=timezone.utc)):
            self.assertEqual(generate_order_number(), 'VRG-2026-000001')
            self.assertEqual(generate_order_number(), 'VRG-2026-000002')
        with patch('django.utils.timezone.now', return_value=datetime(2026, 12, 31, 18, 30, tzinfo=timezone.utc)):
            self.assertEqual(generate_order_number(), 'VRG-2027-000001')

    def test_failed_transaction_rolls_back_counter(self):
        with self.assertRaises(ValueError):
            with transaction.atomic():
                generate_order_number()
                raise ValueError('rollback')
        self.assertFalse(OrderNumberSequence.objects.exists())

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from django.db import connections, close_old_connections
from django.test import TransactionTestCase
from django.urls import reverse
from rest_framework.test import APIClient
from common.test_utils import make_user
from .models import Order, lock_sqlite_order_writes


class OrderNumberLifecycleTests(TestCase):
    def setUp(self):
        self.user = make_user(email='sequence@example.com')

    def order(self, **kwargs):
        return Order.objects.create(customer=self.user, amount=999, payment_method='COD', **kwargs)

    def test_cancel_delete_do_not_reuse_numbers_and_legacy_is_immutable(self):
        first = self.order()
        first.status = 'CANCELLED'
        first.save()
        second = self.order()
        second.delete()
        third = self.order()
        self.assertEqual(int(third.order_number[-6:]), int(first.order_number[-6:]) + 2)
        legacy = self.order(order_number='NXTRK123456')
        legacy.status = 'PROCESSING'
        legacy.save()
        self.assertEqual(legacy.order_number, 'NXTRK123456')
        legacy.order_number = 'VRG-2026-999999'
        with self.assertRaises(ValueError):
            legacy.save()

    def test_secure_tracking_new_and_legacy_links(self):
        client = APIClient()
        for order in (self.order(), self.order(order_number='NXTRK123456')):
            public = reverse('public-track-order', args=[order.order_number])
            self.assertEqual(client.get(public).status_code, 404)
            self.assertEqual(client.get(public, {'token': str(order.tracking_token)}).status_code, 200)
            token_url = reverse('public-order-tracking')
            for query in (str(order.pk), f'ORD{order.pk:06d}', order.order_number, order.order_number.lower()):
                self.assertEqual(client.get(token_url, {'order': query, 'token': str(order.tracking_token)}).status_code, 200)
            self.assertEqual(client.get(token_url, {'order': order.order_number, 'token': 'invalid'}).status_code, 404)
            stranger = make_user(email=f'stranger{order.pk}@example.com')
            client.force_authenticate(stranger)
            self.assertEqual(client.get(public).status_code, 404)
            client.force_authenticate(self.user)
            self.assertEqual(client.get(public).status_code, 200)
            client.force_authenticate(None)


class ConcurrentOrderNumberTests(TransactionTestCase):
    def test_simultaneous_orders(self):
        user = make_user(email='parallel@example.com')
        barrier = Barrier(8)
        def create(index):
            close_old_connections()
            try:
                barrier.wait(timeout=15)
                with transaction.atomic():
                    lock_sqlite_order_writes()
                    # Read before saving, as real checkout services do.
                    Order.objects.filter(customer_id=user.pk).exists()
                    return Order.objects.create(customer_id=user.pk, amount=999, payment_method='COD').order_number
            finally:
                connections.close_all()
        with ThreadPoolExecutor(max_workers=8) as pool:
            numbers = list(pool.map(create, range(8)))
        self.assertEqual(len(set(numbers)), 8)
        self.assertEqual(sorted(int(n[-6:]) for n in numbers), list(range(1, 9)))
        for number in numbers:
            self.assertRegex(number, r'^VRG-\d{4}-\d{6}$')

    def test_duplicate_cod_checkout_requests_share_one_order(self):
        from .tests import _make_address, _seed_cart_item, _valid_payload
        from django.core.cache import cache
        from common.test_utils import patch_pincode_directory
        patch_pincode_directory(self)
        cache.clear()
        user = make_user(email='duplicate@example.com')
        address = _make_address(user)
        # TransactionTestCase flushes migration-seeded catalog rows between
        # tests; explicitly seed the product needed by the real COD endpoint.
        from website_content.models import OrderCardProduct
        OrderCardProduct.objects.update_or_create(slug='custom', defaults={
            'name': 'Custom Card', 'card_type': 'CUSTOM', 'price': '999.00',
            'is_active': True, 'is_published': True,
        })
        _seed_cart_item(user)
        payload = _valid_payload(address, idempotency_key='parallel-checkout-key')
        barrier = Barrier(4)
        def submit(index):
            close_old_connections()
            try:
                client = APIClient()
                client.force_authenticate(user)
                barrier.wait(timeout=15)
                response = client.post(reverse('my-orders'), payload, format='json')
                return response.status_code, response.data
            finally:
                connections.close_all()
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(submit, range(4)))
        for status, body in results:
            self.assertIn(status, (200, 201), body)
        self.assertEqual(Order.objects.filter(customer=user).count(), 1)
        numbers = [body['data']['order_number'] for status, body in results]
        self.assertEqual(len(set(numbers)), 1)
        self.assertEqual(OrderNumberSequence.objects.get().value, 1)

class OrderNumberSurfaceTests(OrderNumberLifecycleTests):
    def test_search_serializers_and_confirmation_email_keep_exact_id(self):
        from accounts.emails import send_order_confirmation_email
        from orders.serializers import OrderSerializer
        from admin_api.orders.serializers import AdminOrderSerializer
        from accounts.models import User
        from django.core.cache import cache
        cache.clear()
        admin = make_user(email='admin-sequence@example.com', role=User.Role.ADMIN, is_staff=True)
        client = APIClient()
        for order in (self.order(), self.order(order_number='NXTRK987654')):
            self.assertEqual(OrderSerializer(order).data['order_number'], order.order_number)
            self.assertEqual(AdminOrderSerializer(order).data['order_number'], order.order_number)
            client.force_authenticate(admin)
            response = client.get(reverse('admin-orders'), {'search': order.order_number.lower()})
            self.assertEqual(response.status_code, 200, response.data)
            self.assertIn(order.order_number, str(response.data))
            from orders.models import Transaction
            Transaction.objects.create(order=order, amount=order.total, method='COD', status='PENDING')
            transactions = client.get(reverse('admin-transactions'), {'search': order.order_number.lower()})
            self.assertEqual(transactions.status_code, 200)
            self.assertIn(order.order_number, str(transactions.data))
            dashboard = client.get(reverse('admin-dashboard'))
            self.assertEqual(dashboard.status_code, 200)
            self.assertIn(order.order_number, str(dashboard.data))
            for route in ('admin-report-orders', 'admin-report-sales'):
                report = client.get(reverse(route))
                self.assertEqual(report.status_code, 200)
                self.assertIn(order.order_number, str(report.data))
            client.force_authenticate(self.user)
            own = client.get(reverse('my-orders'))
            self.assertIn(order.order_number, str(own.data))
            with patch('accounts.onboarding.send_email', return_value=True) as send:
                send_order_confirmation_email(self.user, order)
                args = send.call_args.args
                self.assertIn(order.order_number, args[1])
                self.assertIn(order.order_number, args[2])
                self.assertIn(order.order_number, args[3])
                self.assertIn(f'order=ORD{order.pk:06d}&token={order.tracking_token}', args[3])

class ConcurrentPaymentNumberTests(TransactionTestCase):
    @override_settings(DUMMY_PAYMENTS_ENABLED=True, ONBOARDING_EMAIL_SYNC=True)
    def test_duplicate_dummy_and_gateway_callbacks_consume_one_id_per_session(self):
        from payments.models import CheckoutSession
        from payments.services import confirm_dummy_payment, fulfill_checkout
        from common.test_utils import patch_pincode_directory
        from django.core.cache import cache
        patch_pincode_directory(self)
        cache.clear()
        user = make_user(email='payment-concurrent@example.com')
        line = dict(product_id='custom', name='Custom card', card_type='CUSTOM', color='Black', qty=1,
                    pricing_tier='', unit_price='999.00', original_price=None, discount_type='',
                    discount_value=None, discount_amount=None, promo_code_used='', applied_offer_id=None)
        for provider in ('DUMMY', 'RAZORPAY'):
            session = CheckoutSession.objects.create(
                customer=user, provider=provider, email=user.email, full_name=user.full_name, phone='9876543210',
                email_verified=True, address_line1='123 Test street', city='Hyderabad', district='Hyderabad',
                state='Telangana', pincode='500001', subtotal=999, amount=999, lines=[line],
                recipients=[dict(full_name='Recipient', email=f'{provider.lower()}@example.com', phone='9876543210')],
                razorpay_order_id=f'order_concurrent_{provider}',
            )
            barrier = Barrier(4)
            def pay(index):
                close_old_connections()
                try:
                    barrier.wait(timeout=15)
                    if provider == 'DUMMY':
                        result, _ = confirm_dummy_payment(session.public_id, amount_paise=99900)
                    else:
                        result, _ = fulfill_checkout(session.razorpay_order_id, 'pay_concurrent', via='verify' if index % 2 else 'webhook')
                    return result.order_id
                finally:
                    connections.close_all()
            with ThreadPoolExecutor(max_workers=4) as pool:
                ids = list(pool.map(pay, range(4)))
            self.assertEqual(len(set(ids)), 1)
            created = Order.objects.get(pk=ids[0])
            self.assertRegex(created.order_number, r'^VRG-\d{4}-\d{6}$')
            self.assertEqual(created.transactions.count(), 1)
        self.assertEqual(Order.objects.count(), 2)
        self.assertEqual(OrderNumberSequence.objects.get().value, 2)
