from django.core.cache import cache
from django.test import override_settings
from django.urls import reverse
from rest_framework.test import APITestCase
from rest_framework.exceptions import ValidationError

from accounts.models import User
from admin_api.orders.services import assign_card_to_order
from common.test_utils import make_user
from customer_management.customer_cart.services import add_item
from customer_management.customer_cart.models import CartItem
from nfc_cards.models import NfcCard
from orders.models import Order, RecipientEmailAllocation, RepeatPurchaseConsent
from orders.repeat_purchases import validate_repeat_source
from profiles.models import Profile
from payments import test_shared_profiles as shared_fixtures
from payments import tests as fixtures
from payments.services import create_checkout_session, confirm_dummy_payment, cancel_checkout_session, CheckoutError


@override_settings(RAZORPAY_KEY_ID="rzp_test_key", RAZORPAY_KEY_SECRET=fixtures.KEY_SECRET,
                   RAZORPAY_WEBHOOK_SECRET=fixtures.WEBHOOK_SECRET, ONBOARDING_EMAIL_SYNC=True,
                   BREVO_API_KEY="", EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
                   DUMMY_PAYMENTS_ENABLED=True)
class RepeatPurchaseTests(APITestCase):
    _fake_create_order = shared_fixtures.SharedProfileTests._fake_create_order
    _email_token = shared_fixtures.SharedProfileTests._email_token
    _with_token = shared_fixtures.SharedProfileTests._with_token
    _checkout = shared_fixtures.SharedProfileTests._checkout
    _verify = shared_fixtures.SharedProfileTests._verify
    _webhook = shared_fixtures.SharedProfileTests._webhook
    payload = shared_fixtures.SharedProfileTests.payload
    pay = shared_fixtures.SharedProfileTests.pay

    def setUp(self):
        shared_fixtures.SharedProfileTests.setUp(self)
        _, self.original = self.pay(self.payload(3, "buyer@example.com", "recipient@example.com"))
        self.source = self.original.recipients.first()
        self.buyer = self.original.customer

    def allow(self):
        self.client.force_authenticate(self.source.user)
        response = self.client.post(reverse("repeat-purchase-consents"), {"source_id": self.source.pk, "approved": True}, format="json")
        self.assertEqual(response.status_code, 200, response.content)
        self.client.force_authenticate(self.buyer)

    def add(self, source=None, qty=3, buyer=None):
        return add_item(buyer or self.buyer, dict(product_id="PRD-NEXORA-CUSTOM", card_type="CUSTOM", name="ignored",
                   color_name="Black", qty=qty, repeat_source_id=source or self.source.pk))

    def session(self):
        return create_checkout_session(customer=self.buyer, address_id=self.buyer.addresses.first().pk,
                                       recipients=[{}], provider="DUMMY")

    def test_authorized_digital_source_cannot_be_used_to_order_review_repeat_cards(self):
        self.allow()
        with self.assertRaises(ValidationError):
            add_item(self.buyer, dict(product_id="PRD-NEXORA-GOOGLE-REVIEW", card_type="REVIEW",
                                     name="ignored", color_name="White", qty=3, repeat_source_id=self.source.pk))
        self.assertFalse(CartItem.objects.filter(cart__customer=self.buyer).exists())

    def test_recipient_grant_required_and_scoped_to_source_purchaser(self):
        with self.assertRaises(ValidationError):
            self.add()
        self.client.force_authenticate(self.buyer)
        self.assertEqual(self.client.get(reverse("repeat-purchase-orders")).data["data"], [])
        response = self.client.post(reverse("repeat-purchase-consents"), {"source_id": self.source.pk, "approved": True}, format="json")
        self.assertEqual(response.status_code, 404)
        self.allow()
        result = self.client.get(reverse("repeat-purchase-orders")).data["data"]
        self.assertEqual(len(result), 1)
        self.assertEqual(len(result[0]["profiles"]), 1)
        self.assertEqual(result[0]["profiles"][0]["profile_id"], self.source.profile_id)
        self.assertNotIn("email", result[0]["profiles"][0])
        attacker = make_user(email="attacker@example.com")
        with self.assertRaises(ValidationError):
            self.add(buyer=attacker)

    def test_paid_repeat_reuses_identity_allocation_and_profile_with_retry(self):
        self.allow()
        identity = (User.objects.count(), Profile.objects.count(), RecipientEmailAllocation.objects.count())
        password, username = self.source.user.password, self.source.profile.username
        item = self.add(qty=5)
        self.assertEqual(item.profile_configuration, "SHARED")
        session, _ = confirm_dummy_payment(self.session().public_id)
        order = session.order
        self.assertNotEqual(order.pk, self.original.pk)
        self.assertEqual(order.customer_id, self.buyer.pk)
        self.assertEqual(order.recipients.count(), 5)
        self.assertEqual(set(order.recipients.values_list("profile_id", flat=True)), {self.source.profile_id})
        self.assertEqual(set(order.recipients.values_list("user_id", flat=True)), {self.source.user_id})
        self.assertEqual(set(order.recipients.values_list("email_allocation_id", flat=True)), {self.source.email_allocation_id})
        self.assertEqual((User.objects.count(), Profile.objects.count(), RecipientEmailAllocation.objects.count()), identity)
        self.source.user.refresh_from_db(); self.source.profile.refresh_from_db()
        self.assertEqual((self.source.user.password, self.source.profile.username), (password, username))
        again, _ = confirm_dummy_payment(session.public_id)
        self.assertEqual(again.order_id, order.pk)
        for row in order.recipients.all():
            card = NfcCard.objects.create(uid=f"REPEAT{row.pk}", serial_number=f"REPEAT{row.pk}")
            assign_card_to_order(order, card, recipient_id=row.pk)
            card.refresh_from_db()
            self.assertEqual(card.user_id, self.source.user_id)
        self.assertEqual(self.original.recipients.count(), 3)
        history = self.client.get(reverse("my-orders")).data["data"]
        self.assertEqual(len(history), 2)
        self.client.force_authenticate(make_user("directory-admin@example.com", role=User.Role.ADMIN))
        listed = self.client.get(reverse("admin-customers")).data["data"]
        self.assertEqual([(row["id"], row["recipient_allocation_count"]) for row in listed], [(self.source.user_id, 8)])

    def test_revocation_and_suspension_rechecked_at_payment(self):
        self.allow(); self.add()
        session = self.session()
        RepeatPurchaseConsent.objects.all().delete()
        with self.assertRaises(CheckoutError):
            confirm_dummy_payment(session.public_id)
        self.assertEqual(Order.objects.count(), 1)
        cancel_checkout_session(session.public_id)
        self.assertTrue(RecipientEmailAllocation.objects.filter(pk=self.source.email_allocation_id).exists())
        self.allow()
        self.source.profile.status = "SUSPENDED"; self.source.profile.save()
        with self.assertRaises(ValidationError):
            self.add()

    def test_cancelled_refunded_inactive_and_missing_profile_sources_rejected(self):
        self.allow()
        for field, value in (("status", "CANCELLED"), ("payment_status", "REFUNDED")):
            old = getattr(self.original, field)
            setattr(self.original, field, value); self.original.save()
            with self.assertRaises(ValueError):
                validate_repeat_source(self.source.pk, self.buyer.email)
            setattr(self.original, field, old); self.original.save()
        self.source.user.is_active = False; self.source.user.save()
        with self.assertRaises(ValueError):
            validate_repeat_source(self.source.pk, self.buyer.email)
        self.source.user.is_active = True; self.source.user.save()
        self.source.profile = None; self.source.save()
        with self.assertRaises(ValueError):
            validate_repeat_source(self.source.pk, self.buyer.email)

    def test_self_profile_needs_no_third_party_consent(self):
        cache.clear()
        _, order = self.pay(self.payload(1, "self@example.com", "self@example.com"))
        source = order.recipients.get()
        item = self.add(source.pk, buyer=order.customer)
        self.assertEqual(item.repeat_source_id, source.pk)

    def test_individual_profile_can_buy_replacements_without_changing_the_original_card(self):
        cache.clear()
        _, original = self.pay(fixtures._guest_payload(email="self@example.com"))
        source = original.recipients.get()
        self.assertEqual(source.profile_configuration, "INDIVIDUAL")
        card = NfcCard.objects.create(uid="ORIGINAL", serial_number="ORIGINAL")
        assign_card_to_order(original, card, recipient_id=source.pk)
        card.refresh_from_db()
        original_url = card.programming_url
        self.assertTrue(original_url)
        admin = make_user(email="repeat-admin@example.com", role=User.Role.ADMIN)
        identity_counts = (User.objects.count(), Profile.objects.count(), RecipientEmailAllocation.objects.count())
        programming_urls = set()

        for qty, original_status in ((1, NfcCard.Status.LOST), (2, NfcCard.Status.INACTIVE)):
            with self.subTest(qty=qty, original_status=original_status):
                card.status = original_status
                card.save(update_fields=["status"])
                self.client.force_authenticate(original.customer)
                eligible = self.client.get(reverse("repeat-purchase-orders"))
                self.assertIn(source.pk, {profile["source_id"] for order in eligible.data["data"] for profile in order["profiles"]})
                added = self.client.post(reverse("customer-cart-items"), {
                    "product_id": "PRD-NEXORA-CUSTOM", "card_type": "CUSTOM", "name": "Custom NFC Card",
                    "color_name": "Black", "qty": qty, "repeat_source_id": source.pk,
                }, format="json")
                self.assertEqual(added.status_code, 201, added.content)
                line = added.data["data"]["items"][0]
                self.assertEqual((line["qty"], line["profile_configuration"], line["repeat_source_id"]), (qty, "SHARED", source.pk))
                self.assertEqual(line["repeat_recipient"]["email"], source.email)
                checkout = self.client.post(reverse("razorpay-checkout"), {
                    "provider": "dummy", "address_id": original.customer.addresses.first().pk,
                    "recipients": [line["repeat_recipient"]],
                }, format="json")
                self.assertEqual(checkout.status_code, 201, checkout.content)
                paid = self.client.post(reverse("dummy-payment-confirm"), {
                    field: checkout.data["data"][field] for field in ("checkout_id", "amount")
                }, format="json")
                self.assertEqual(paid.status_code, 200, paid.content)
                order = Order.objects.get(pk=paid.data["data"]["order_id"])
                self.assertNotEqual(order.pk, original.pk)
                self.assertEqual(order.payment_status, Order.PaymentStatus.PAID)
                self.assertEqual(order.recipients.count(), qty)

                self.client.force_authenticate(admin)
                for row in order.recipients.all():
                    self.assertEqual((row.email, row.user_id, row.profile_id), (source.email, source.user_id, source.profile_id))
                    added_card = NfcCard.objects.create(uid=f"REPLACE{row.pk}", serial_number=f"REPLACE{row.pk}")
                    assigned = self.client.post(reverse("admin-order-assign-card", args=[order.pk]), {
                        "card_id": added_card.pk, "recipient_id": row.pk,
                    }, format="json")
                    self.assertEqual(assigned.status_code, 200, assigned.content)
                    row.refresh_from_db()
                    added_card.refresh_from_db()
                    self.assertEqual(row.assigned_card_id, added_card.pk)
                    self.assertEqual(added_card.user_id, source.user_id)
                    self.assertTrue(added_card.programming_url)
                    programming_urls.add(added_card.programming_url)
                card.refresh_from_db()
                source.refresh_from_db()
                self.assertEqual((card.status, card.programming_url, source.assigned_card_id), (original_status, original_url, card.pk))
                self.assertNotIn(original_url, programming_urls)
        self.assertEqual(len(programming_urls), 3)
        self.assertEqual((User.objects.count(), Profile.objects.count(), RecipientEmailAllocation.objects.count()), identity_counts)

    def test_read_only_recipient_cannot_be_changed_and_targets_do_not_merge(self):
        self.allow(); self.add()
        with self.assertRaises(CheckoutError):
            create_checkout_session(customer=self.buyer, address_id=self.buyer.addresses.first().pk,
                recipients=[{"email": "other@example.com"}], provider="DUMMY")
        add_item(self.buyer, dict(product_id="PRD-NEXORA-CUSTOM", card_type="CUSTOM", name="ignored", color_name="Black", qty=1, profile_configuration="SHARED"))
        self.assertEqual(CartItem.objects.filter(cart__customer=self.buyer).count(), 2)

    def test_review_only_source_and_forged_guest_target_rejected(self):
        self.allow()
        self.source.card_type = "REVIEW"; self.source.save()
        with self.assertRaises(ValidationError):
            self.add()
        from payments.services import guest_lines
        with self.assertRaises(CheckoutError):
            guest_lines([dict(product_id="PRD-NEXORA-CUSTOM", qty=1, repeat_source_id=self.source.pk)])

    def test_authenticated_cart_and_razorpay_api_preserve_target_and_retry(self):
        self.allow()
        response = self.client.post(reverse("customer-cart-items"), dict(product_id="PRD-NEXORA-CUSTOM",
            card_type="CUSTOM", name="ignored", color_name="Black", qty=3, repeat_source_id=self.source.pk), format="json")
        self.assertEqual(response.status_code, 201, response.content)
        item = response.data["data"]["items"][0]
        self.assertEqual(item["repeat_source_id"], self.source.pk)
        self.assertEqual(item["repeat_recipient"]["profile_id"], self.source.profile_id)
        response = self.client.post(reverse("razorpay-checkout"), dict(address_id=self.buyer.addresses.first().pk,
                                    recipients=[{}]), format="json")
        self.assertEqual(response.status_code, 201, response.content)
        checkout = response.data["data"]
        paid = self._verify(checkout)
        self.assertEqual(paid.status_code, 200, paid.content)
        order_count = Order.objects.count()
        self.assertEqual(self._verify(checkout).status_code, 200)
        self.assertEqual(self._webhook("payment.captured", checkout["razorpay_order_id"], checkout["amount"]).status_code, 200)
        self.assertEqual(Order.objects.count(), order_count)

    def test_two_inflight_repeat_payments_keep_one_identity_and_allocation(self):
        self.allow(); self.add(qty=1)
        first, second = self.session(), self.session()
        before = (User.objects.count(), Profile.objects.count(), RecipientEmailAllocation.objects.count())
        second, _ = confirm_dummy_payment(second.public_id)
        first, _ = confirm_dummy_payment(first.public_id)
        self.assertNotEqual(first.order_id, second.order_id)
        self.assertEqual((User.objects.count(), Profile.objects.count(), RecipientEmailAllocation.objects.count()), before)
        self.assertEqual(first.order.recipients.get().profile_id, self.source.profile_id)
        self.assertEqual(second.order.recipients.get().profile_id, self.source.profile_id)

    def test_eligibility_paginates_older_orders_and_deduplicates_shared_profiles(self):
        from orders.models import OrderRecipient, OrderItem, Transaction
        self.allow()
        for index in range(11):
            order = Order.objects.create(customer=self.buyer, amount="10", payment_method="DUMMY", payment_status="PAID")
            OrderItem.objects.create(order=order, product_id="PRD-NEXORA-CUSTOM", name="Digital", card_type="CUSTOM", color="Black", qty=1, price="10")
            OrderRecipient.objects.create(order=order, name=self.source.name, email=self.source.email, phone=self.source.phone,
                                          user=self.source.user, profile=self.source.profile, card_type="CUSTOM")
            Transaction.objects.create(order=order, amount="10", method="DUMMY", status="PAID")
            RepeatPurchaseConsent.objects.create(source_order=order, profile=self.source.profile)
        first = self.client.get(reverse("repeat-purchase-orders"))
        self.assertEqual(first.data["pagination"]["count"], 12)
        second = self.client.get(reverse("repeat-purchase-orders"), {"page": 2})
        self.assertEqual(len(second.data["data"]), 2)
        original = next(o for o in second.data["data"] if o["id"] == self.original.pk)
        self.assertEqual(len(original["profiles"]), 1)

    def test_repeat_cod_order_is_separate_and_preserves_target(self):
        self.allow(); self.add(qty=3)
        response = self.client.post(reverse("my-orders"), dict(payment_method="COD", idempotency_key="repeat-cod",
             address_id=self.buyer.addresses.first().pk, recipients=[{}]), format="json")
        self.assertEqual(response.status_code, 201, response.content)
        order = Order.objects.get(pk=response.data["data"]["id"])
        self.assertEqual(order.recipients.count(), 3)
        self.assertEqual(set(order.recipients.values_list("repeat_source_id", flat=True)), {self.source.pk})
        self.assertNotEqual(order.pk, self.original.pk)
