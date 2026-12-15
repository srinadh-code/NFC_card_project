"""Real payment -> purchaser session -> Processing -> recipient activation."""
import re

from django.conf import settings
from django.core import mail
from django.test import override_settings
from django.urls import reverse
from django.utils.html import escape
from rest_framework.test import APITestCase
from rest_framework_simplejwt.tokens import RefreshToken
from accounts import onboarding
from accounts.models import User
from orders.models import Order
from payments import test_purchaser_setup as fixtures
from payments.tests import KEY_SECRET, WEBHOOK_SECRET, _guest_payload, _sign
from profiles.models import Profile


@override_settings(RAZORPAY_KEY_ID='rzp_test_key', RAZORPAY_KEY_SECRET=KEY_SECRET,
                   RAZORPAY_WEBHOOK_SECRET=WEBHOOK_SECRET, DUMMY_PAYMENTS_ENABLED=True,
                   ONBOARDING_EMAIL_SYNC=True, BREVO_API_KEY='',
                   EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
class PostPaymentActivationTests(APITestCase):
    setUp = fixtures.PurchaserSetupTests.setUp
    _fake_create_order = fixtures.PurchaserSetupTests._fake_create_order
    _with_token = fixtures.PurchaserSetupTests._with_token
    _checkout = fixtures.PurchaserSetupTests._checkout
    _email_token = fixtures.PurchaserSetupTests._email_token
    _processing = fixtures.PurchaserSetupTests._processing
    _complete = fixtures.PurchaserSetupTests._complete
    _token = fixtures.PurchaserSetupTests._token

    def browser_email_proof(self, email):
        session_ref = "verified-browser-checkout"
        sent = self.client.post(reverse('checkout-otp-send'), {
            'channel': 'EMAIL', 'destination': email, 'session_ref': session_ref,
        }, format='json')
        self.assertEqual(sent.status_code, 200, sent.data)
        code = re.search(r"verification code is:\s+(\d{6})", mail.outbox[-1].body).group(1)
        checked = self.client.post(reverse('checkout-otp-verify'), {
            'channel': 'EMAIL', 'destination': email, 'session_ref': session_ref, 'code': code,
        }, format='json')
        self.assertEqual(checked.status_code, 200, checked.data)
        return {'email_verification_token': checked.data['data']['verification_token'], 'session_ref': session_ref}

    def checkout(self, provider='razorpay', *, include_buyer=True):
        email = 'direct.buyer@example.com'
        proof = self.browser_email_proof(email)
        recipients = [fixtures.recipient('other.recipient@example.com')]
        if include_buyer:
            recipients.insert(0, fixtures.recipient(email))
        payload = _guest_payload(email=email, qty=len(recipients))
        payload.update(provider=provider, recipients=recipients, **proof)
        checkout = self._checkout(payload)
        if provider == 'dummy':
            route = 'dummy-payment-confirm'
            body = {'checkout_id': checkout['checkout_id'], 'amount': checkout['amount']}
        else:
            route = 'razorpay-verify'
            body = {'razorpay_order_id': checkout['razorpay_order_id'], 'razorpay_payment_id': 'pay_direct',
                    'razorpay_signature': _sign(checkout['razorpay_order_id'], 'pay_direct')}
        return checkout, route, body, proof

    def pay(self, route, body):
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(reverse(route), body, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        return response.data['data']

    def assert_setup_link(self, message, *, purchaser=False):
        link = f"{settings.FRONTEND_URL.rstrip('/')}/set-password?token={self._token(message)}"
        if purchaser:
            link += "&purpose=purchaser"
        self.assertIn(f"Set Your Password: {link}\n", message.body)
        html = next(content for content, kind in message.alternatives if kind == "text/html")
        escaped_link = escape(link)
        self.assertEqual(html.count(f'href="{escaped_link}"'), 2)
        self.assertIn(f">{escaped_link}</a>", html)

    def acceptance(self, provider):
        checkout, route, body, proof = self.checkout(provider)
        paid = self.pay(route, {**body, **proof})
        self.assertEqual(paid['purchaser_setup'], 'recipient')
        self.assertFalse(any(message.subject == fixtures.SETUP_SUBJECT for message in mail.outbox))
        auth = paid['purchaser_auth']
        self.assertEqual(auth['user']['roles'], ['PURCHASER'])
        user = User.objects.get(email=checkout['prefill']['email'])
        self.assertTrue(user.must_change_password)
        self.assertFalse(user.has_usable_password(), 'No password setup occurs before My Orders')
        headers = {'HTTP_AUTHORIZATION': f"Bearer {auth['access']}"}
        self.assertEqual(self.client.get(reverse('auth-me'), **headers).status_code, 200)
        orders = self.client.get(reverse('my-orders'), **headers)
        self.assertEqual([r['id'] for r in orders.data['data']], [paid['order_id']])
        self.assertEqual(self.client.get(reverse('my-order-detail', args=[paid['order_id']]), **headers).status_code, 200)
        for name in ('customer-dashboard', 'profile-me'):
            self.assertEqual(self.client.get(reverse(name), **headers).status_code, 403)
        self.assertFalse(self.client.get(reverse('customer-google-review'), **headers).data['data']['eligible'])
        refreshed = self.client.post(reverse('auth-token-refresh'), {'refresh': auth['refresh']}, format='json')
        self.assertEqual(refreshed.status_code, 200, refreshed.data)
        old_refresh = refreshed.data['refresh'] if 'refresh' in refreshed.data else refreshed.data['data']['refresh']
        # An ordinary JWT still cannot bypass mandatory setup.
        unscoped = str(RefreshToken.for_user(user).access_token)
        self.assertEqual(self.client.get(reverse('my-orders'), HTTP_AUTHORIZATION=f'Bearer {unscoped}').status_code, 401)
        order = Order.objects.get(pk=paid['order_id'])
        old_password = user.password
        self._processing(order)
        messages = [m for m in mail.outbox if m.subject == onboarding.ACTIVATION_SUBJECT]
        self.assertCountEqual([m.to[0] for m in messages], [user.email, 'other.recipient@example.com'])
        for message in messages:
            self.assert_setup_link(message)
        user.refresh_from_db()
        self.assertEqual(user.password, old_password)
        self.assertEqual(self.client.get(reverse('my-orders'), **headers).status_code, 200)
        self.assertEqual(self.client.get(reverse('customer-dashboard'), **headers).status_code, 403)
        with self.captureOnCommitCallbacks(execute=True):
            onboarding.start_activation_for_order(order, sync=True)
        self.assertEqual(len([m for m in mail.outbox if m.subject == onboarding.ACTIVATION_SUBJECT]), 2)
        message = next(m for m in messages if m.to == [user.email])
        activation = self._complete(self._token(message), purpose='recipient')
        self.assertEqual(activation.status_code, 200, activation.data)
        active = activation.data['data']['auth']
        self.assertEqual(active['dashboard_url'], '/dashboard')
        self.assertEqual(active['user']['id'], user.pk)
        self.assertEqual(active['user']['roles'], ['PURCHASER', 'RECIPIENT'])
        active_headers = {'HTTP_AUTHORIZATION': f"Bearer {active['access']}"}
        for name in ('customer-dashboard', 'profile-me', 'my-orders', 'auth-me'):
            self.assertEqual(self.client.get(reverse(name), **active_headers).status_code, 200)
        self.assertEqual(self.client.post(reverse('auth-token-refresh'), {'refresh': old_refresh}, format='json').status_code, 401)
        self.assertEqual(self._complete(self._token(message), purpose='recipient').status_code, 400)
        self.assertEqual(User.objects.filter(email=user.email).count(), 1)
        self.assertEqual(Profile.objects.filter(user=user).count(), 1)
        login = self.client.post(reverse('auth-login'), {'email': user.email, 'password': fixtures.PASSWORD}, format='json')
        self.assertEqual(login.status_code, 200, login.data)
        self.assertEqual(login.data['data']['user']['roles'], ['PURCHASER', 'RECIPIENT'])
        other = next(m for m in messages if m.to != [user.email])
        normal = self._complete(self._token(other), purpose='recipient')
        self.assertEqual(normal.status_code, 200)
        self.assertNotIn('auth', normal.data['data'], 'Normal recipient completion contract stays unchanged')
        self.assertEqual(self.client.post(reverse('auth-login'), {'email': other.to[0], 'password': fixtures.PASSWORD}, format='json').data['data']['user']['roles'], ['RECIPIENT'])

    @override_settings(DJANGO_ENV="production", FRONTEND_URL="https://shop.example.test/")
    def test_exact_two_card_workflow_razorpay(self):
        self.acceptance('razorpay')

    @override_settings(DJANGO_ENV="development", FRONTEND_URL="http://localhost:5173")
    def test_exact_two_card_workflow_dummy(self):
        self.acceptance('dummy')

    @override_settings(DJANGO_ENV="development", FRONTEND_URL="http://localhost:5173")
    def test_purchaser_only_still_receives_the_secure_setup_email(self):
        _, route, body, proof = self.checkout('dummy', include_buyer=False)
        paid = self.pay(route, {**body, **proof})
        self.assertEqual(paid['purchaser_setup'], 'required')
        self.assertEqual(paid['purchaser_auth']['user']['roles'], ['PURCHASER'])
        setup_email, = [message for message in mail.outbox if message.subject == fixtures.SETUP_SUBJECT]
        self.assert_setup_link(setup_email, purchaser=True)
        self.assertEqual(self._complete(self._token(setup_email)).status_code, 200)

    def test_payment_reference_and_invalid_email_proof_do_not_grant_sessions(self):
        _, route, body, proof = self.checkout('dummy')
        for supplied in ({}, {**proof, 'session_ref': 'wrong-browser'}, {**proof, 'email_verification_token': 'invalid'}):
            with self.subTest(proof=supplied):
                paid = self.pay(route, {**body, **supplied})
                self.assertIsNone(paid['purchaser_auth'])
        auth = self.pay(route, {**body, **proof})['purchaser_auth']
        self.assertIsNotNone(auth)
        self.assertEqual(Order.objects.count(), 1)
        user = User.objects.get(pk=auth['user']['id'])
        user.email = 'changed@example.com'
        user.save(update_fields=['email'])
        self.assertIsNone(self.pay(route, {**body, **proof})['purchaser_auth'])

    def test_invalid_signature_and_wrong_amount_never_return_sessions(self):
        _, route, body, proof = self.checkout()
        bad = self.client.post(reverse(route), {**body, **proof, 'razorpay_signature': 'invalid'}, format='json')
        self.assertEqual(bad.status_code, 400)
        self.assertNotIn('data', bad.data)
        self.assertFalse(Order.objects.exists())


    def test_purchaser_scope_is_bound_to_paid_checkout_and_still_allows_refund_history(self):
        from uuid import uuid4
        checkout, route, body, proof = self.checkout('dummy')
        paid = self.pay(route, {**body, **proof})
        auth = paid['purchaser_auth']
        user = User.objects.get(pk=auth['user']['id'])
        forged_scope = RefreshToken.for_user(user)
        forged_scope['purchaser_checkout'] = str(uuid4())
        self.assertEqual(self.client.get(reverse('my-orders'), HTTP_AUTHORIZATION=f'Bearer {forged_scope.access_token}').status_code, 401)
        self.assertEqual(self.client.post(reverse('auth-token-refresh'), {'refresh': str(forged_scope)}, format='json').status_code, 401)
        order = Order.objects.get(pk=paid['order_id'])
        order.payment_status = 'REFUNDED'
        order.save(update_fields=['payment_status'])
        headers = {'HTTP_AUTHORIZATION': f"Bearer {auth['access']}"}
        self.assertEqual(self.client.get(reverse('my-orders'), **headers).status_code, 200)
        self.assertEqual(self.client.get(reverse('customer-dashboard'), **headers).status_code, 403)
        user.is_active = False
        user.save(update_fields=['is_active'])
        self.assertEqual(self.client.get(reverse('my-orders'), **headers).status_code, 401)
        self.assertIsNone(self.pay(route, {**body, **proof})['purchaser_auth'])

    def test_expired_email_proof_and_incorrect_amount_do_not_issue_sessions(self):
        from django.utils import timezone
        from datetime import timedelta
        from payments.models import CheckoutVerification
        _, route, body, proof = self.checkout('dummy')
        mismatch = self.client.post(reverse(route), {**body, **proof, 'amount': body['amount'] + 1}, format='json')
        self.assertEqual(mismatch.status_code, 409)
        self.assertNotIn('data', mismatch.data)
        self.assertFalse(Order.objects.exists())
        CheckoutVerification.objects.update(token_expires_at=timezone.now() - timedelta(seconds=1))
        self.assertIsNone(self.pay(route, {**body, **proof})['purchaser_auth'])
