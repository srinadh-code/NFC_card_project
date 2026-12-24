from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
from urllib.parse import unquote, urlsplit
from uuid import uuid4

from django.contrib import admin
from django.db import close_old_connections
from django.test import RequestFactory, TransactionTestCase, override_settings
from django.urls import reverse

from accounts.models import User
from analytics.models import TapEvent
from common.test_utils import AuthenticatedAPITestCase, make_user, patch_pincode_directory
from customer_management.customer_addresses.models import CustomerAddress
from customer_management.customer_dashboard.tests import paid_card_slots
from nfc_cards.models import NfcCard
from orders.models import Order, OrderItem, Transaction
from payments.razorpay import RazorpayError
from payments.models import CheckoutSession
from payments.services import CheckoutError, confirm_dummy_payment, create_checkout_session, fulfill_checkout
from profiles.models import Profile
from website_content.models import OrderCardProduct


def setup_replacement_fixture(test):
    test.profile = Profile.ensure_for_user(test.user)
    test.address = CustomerAddress.objects.create(
        customer=test.user, label="Home", full_name="Card Owner", phone="9876543210",
        address_line1="Fixture Street", city="Hyderabad", district="Hyderabad", state="Telangana",
        pincode="500001", country="India",
    )
    test.user.phone = test.address.phone
    test.user.save(update_fields=["phone"])
    for slug, card_type, price in [("custom", "CUSTOM", 999), ("google-review", "REVIEW", 499)]:
        OrderCardProduct.objects.update_or_create(slug=slug, defaults={
            "name": "Test NFC Card", "card_type": card_type, "price": price,
            "is_active": True, "is_published": True,
        })


@override_settings(DUMMY_PAYMENTS_ENABLED=True, PUBLIC_NFC_BASE_URL="https://cards.example.com", BREVO_API_KEY="")
class CardReplacementTests(AuthenticatedAPITestCase):
    def setUp(self):
        super().setUp()
        setup_replacement_fixture(self)
        self.admin = make_user(email="admin@example.com", role="ADMIN", is_staff=True)

    def make_slots(self, kind, statuses, **kwargs):
        slots = paid_card_slots(self.other_user, self.user, kind, statuses, **kwargs)
        for row in slots:
            row.profile = self.profile
            row.save(update_fields=["profile"])
        return slots

    def scan(self, card, **query):
        part = unquote(urlsplit(card.programming_url).path.rsplit("/", 1)[-1])
        return self.client.get(reverse("nfc-cards-resolve", args=[part]), query)

    def mark(self, card):
        return self.client.post(reverse("nfc-cards-mark-lost", args=[card.pk]))

    def quote(self, card, **extra):
        return self.client.post(reverse("existing-profile-quote"), {"replacement_card_id": card.pk, **extra}, format="json")

    def checkout(self, card, provider="dummy"):
        response = self.client.post(reverse("razorpay-checkout"), {
            "provider": provider, "preview": True, "address_id": self.address.pk,
            "existing_profile_purchase": {"replacement_card_id": card.pk},
            "recipients": [{"email": "tampered@example.com"}], "amount": 1,
        }, format="json")
        self.assertEqual(response.status_code, 201, response.data)
        return response.data["data"]

    def pay(self, checkout):
        response = self.client.post(reverse("dummy-payment-confirm"), {
            "checkout_id": checkout["checkout_id"], "amount": checkout["amount"],
        }, format="json")
        self.assertEqual(response.status_code, 200, response.data)
        return Order.objects.get(pk=response.data["data"]["order_id"])

    def assign(self, order, **card_selection):
        self.client.force_authenticate(self.admin)
        response = self.client.post(reverse("admin-order-fulfilment", args=[order.pk]), {
            "request_id": str(uuid4()), "cards": [{"recipient_id": order.recipients.get().pk, **card_selection}],
        }, format="json")
        self.assertEqual(response.status_code, 200, response.data)
        order.refresh_from_db()
        return order.assigned_card

    def activate(self, card):
        return self.client.post(reverse("nfc-cards-activate-assigned", args=[card.pk]))

    def test_gifted_shared_digital_card_is_independent_and_replacement_uses_inventory(self):
        original, sibling = self.make_slots("CUSTOM", ["ACTIVE", "ACTIVE"], shared=True)
        old = original.assigned_card
        self.assertEqual(self.scan(old).status_code, 200)
        self.client.force_authenticate(self.other_user)
        self.assertEqual(self.mark(old).status_code, 403)
        self.assertEqual(self.quote(old).status_code, 400)
        self.client.force_authenticate(self.user)
        self.assertEqual(self.quote(old).status_code, 400)
        self.assertEqual(self.mark(old).status_code, 200)
        self.assertEqual(self.mark(old).status_code, 200)
        self.assertEqual(self.scan(old, source="qr").status_code, 404)
        self.assertEqual(self.scan(sibling.assigned_card).status_code, 200)
        self.assertEqual(TapEvent.objects.filter(card=old).count(), 1)
        self.assertEqual(self.activate(old).status_code, 400)
        self.assertEqual(self.client.post(reverse("nfc-activate"), {"uid": old.uid}).status_code, 400)
        self.assertEqual(self.quote(old, qty=2).status_code, 400)
        quote = self.quote(old, source_id=sibling.pk, product_id="PRD-NEXORA-GOOGLE-REVIEW").data["data"]
        self.assertEqual(quote["replacement"]["configuration"], "SHARED")
        self.assertEqual(quote["replacement"]["original_order_number"], original.order.order_number)
        self.assertNotIn(self.other_user.email, str(quote))
        self.assertEqual(quote["cart"]["items"][0]["card_type"], "CUSTOM")
        checkout = self.checkout(old)
        self.assertEqual(checkout["amount"], round(float(quote["cart"]["total"]) * 100))
        self.assertEqual(self.checkout(old)["checkout_id"], checkout["checkout_id"])
        self.assertEqual(self.client.post(reverse("checkout-cancel"), {
            "checkout_id": checkout["checkout_id"], "checkout_token": checkout["checkout_token"],
        }, format="json").status_code, 200)
        fresh = self.checkout(old)
        self.assertNotEqual(checkout["checkout_id"], fresh["checkout_id"])
        owners, profiles = User.objects.count(), Profile.objects.count()
        paid = self.pay(fresh)
        self.assertEqual(self.pay(fresh).pk, paid.pk)
        self.assertEqual(Transaction.objects.filter(order=paid).count(), 1)
        self.assertEqual((paid.replacement_for_id, paid.customer_id), (old.pk, self.user.pk))
        recipient = paid.recipients.get()
        self.assertEqual((recipient.user_id, recipient.profile_id, recipient.profile_configuration), (self.user.pk, self.profile.pk, "SHARED"))
        self.assertEqual((User.objects.count(), Profile.objects.count()), (owners, profiles))
        self.assertEqual(self.quote(old).status_code, 400)
        order = self.client.get(reverse("my-order-detail", args=[paid.pk])).data["data"]
        self.assertEqual(order["replacement"]["card_id"], old.pk)
        self.assertEqual(self.client.get(reverse("my-order-detail", args=[original.order_id])).status_code, 404)
        card_data = self.client.get(reverse("nfc-my-card")).data["data"]
        self.assertEqual(next(card for card in card_data if card["id"] == old.pk)["replacement"]["progress"], "AWAITING_ASSIGNMENT")

        self.client.force_authenticate(self.admin)
        summary = self.client.get(reverse("admin-order-fulfilment", args=[paid.pk])).data["data"]
        self.assertEqual((summary["replacement"]["card_id"], summary["groups"][0]["configuration"], summary["remaining"]), (old.pk, "SHARED", 1))
        self.assertEqual(self.client.post(reverse("nfc-cards-admin-activate", args=[old.pk]), {"restore_lost": True}, format="json").status_code, 409)
        card = NfcCard.objects.create(uid="NEW-DIGITAL-CARD", serial_number="NEW-DIGITAL", card_type="CUSTOM")
        shortcut = self.client.patch(reverse("admin-card-detail", args=[card.pk]), {
            "customer_email": self.user.email, "recipient_id": recipient.pk, "status": "ACTIVE",
        }, format="json")
        self.assertEqual(shortcut.status_code, 400, shortcut.data)
        self.assertIn("A replacement card starts as Assigned.", str(shortcut.data))
        card.refresh_from_db()
        self.assertEqual((card.user_id, card.status), (None, "UNASSIGNED"))
        new_card = self.assign(paid, card_id=card.pk)
        self.assertEqual(new_card.pk, card.pk)
        self.assertEqual(new_card.status, "ASSIGNED")
        request = RequestFactory().get("/admin/")
        self.admin.is_superuser = True
        request.user = self.admin
        old.refresh_from_db()
        model_admin = admin.site.get_model_admin(NfcCard)
        for protected_card in (new_card, old):
            self.assertFalse(model_admin.has_delete_permission(request, protected_card))
            self.assertFalse({"status", "programmed_at", "user", "uid"} & model_admin.get_form(request, protected_card).base_fields.keys())
        order_admin = admin.site.get_model_admin(Order)
        self.assertFalse(order_admin.has_delete_permission(request, paid))
        self.assertFalse({"replacement_for", "assigned_card", "customer"} & order_admin.get_form(request, paid).base_fields.keys())
        self.assertEqual(self.scan(new_card).status_code, 404)
        self.client.force_authenticate(self.user)
        self.assertEqual(self.activate(new_card).status_code, 409)
        self.client.force_authenticate(self.admin)
        self.assertEqual(self.client.post(reverse("admin-card-programming", args=[card.pk]), {"confirmed": True}, format="json").status_code, 200)
        inventory = self.client.get(reverse("admin-cards"), {"purchase_type": "REPLACEMENT"}).data["data"]
        self.assertEqual([(row["id"], row["replaces_card_id"]) for row in inventory], [(card.pk, old.pk)])
        self.client.force_authenticate(self.user)
        self.assertEqual(self.activate(new_card).status_code, 200)
        self.assertEqual(self.scan(new_card).data["data"]["redirect_url"], self.profile.public_url_path)
        self.assertEqual(self.scan(old).status_code, 404)
        cards = {row["id"]: row for row in self.client.get(reverse("nfc-my-card")).data["data"]}
        self.assertEqual(cards[old.pk]["replacement"]["progress"], "ACTIVE")
        self.assertEqual(cards[new_card.pk]["replaces_card_id"], old.pk)
        counts = self.client.get(reverse("customer-dashboard")).data["data"]["card_counts"]
        self.assertEqual((counts["total"], counts["active"], counts["inactive"], counts["lost"]), (3, 2, 0, 1))
        self.assertEqual(self.client.post(reverse("nfc-deactivate"), {"uid": card.uid}).status_code, 200)
        self.assertEqual(self.activate(card).status_code, 200)

    def test_inactive_review_replacement_retains_exact_group_and_can_itself_be_replaced(self):
        destination = "https://www.google.com/maps?cid=12345"
        independent, = self.make_slots("REVIEW", ["ACTIVE"], business="Separate Store", destination="https://www.google.com/maps?cid=77777")
        source, sibling = self.make_slots("REVIEW", ["INACTIVE", "ACTIVE"], shared=True, business="Book Shop", destination=destination)
        old = source.assigned_card
        self.assertEqual(self.mark(old).status_code, 200)
        self.assertEqual(self.scan(old, source="qr", redirect=1).status_code, 404)
        self.assertEqual(self.scan(sibling.assigned_card, redirect=1)["Location"], destination)
        self.assertEqual(self.scan(independent.assigned_card, redirect=1)["Location"], "https://www.google.com/maps?cid=77777")
        order = self.pay(self.checkout(old))
        stock = NfcCard.objects.create(uid="REVIEW-STOCK", serial_number="REVIEW-STOCK", card_type="REVIEW")
        claimed = self.client.post(reverse("nfc-activate"), {"uid": stock.uid})
        self.assertEqual(claimed.status_code, 400, claimed.data)
        stock.refresh_from_db()
        self.assertEqual((stock.user_id, stock.status), (None, "UNASSIGNED"))
        self.assertIsNone(order.recipients.get().assigned_card_id)
        card = self.assign(order, new_card={"uid": "REVIEW-REPLACEMENT", "serial_number": "REVIEW-REPLACEMENT"})
        self.assertNotEqual(card.programming_url, old.programming_url)
        programming = reverse("admin-card-programming", args=[card.pk])
        self.assertEqual(self.client.post(programming, {"confirmed": True, "readback_url": old.programming_url}, format="json").status_code, 400)
        confirmed = self.client.post(programming, {"confirmed": True, "readback_url": card.programming_url}, format="json")
        self.assertEqual(confirmed.status_code, 200, confirmed.data)
        self.client.force_authenticate(self.user)
        self.assertEqual(self.activate(card).status_code, 200)
        self.assertEqual(self.scan(card, source="qr", redirect=1)["Location"], destination)
        self.assertEqual(self.scan(old).status_code, 404)
        review = self.client.get(reverse("customer-google-review"), {"group_id": source.pk}).data["data"]
        self.assertEqual(len(review["groups"]), 2)
        self.assertEqual(next(entry for entry in review["cards"] if entry["id"] == card.pk)["purchase_type"], "REPLACEMENT")
        self.assertEqual(self.mark(card).status_code, 200)
        followup = self.pay(self.checkout(card))
        self.assertEqual(followup.recipients.get().repeat_source_id, source.pk)
        self.assertEqual(followup.replacement_for_id, card.pk)

    def test_gateway_retry_reuses_same_payable_checkout_until_fulfilled(self):
        row, = self.make_slots("CUSTOM", ["LOST"])
        old = row.assigned_card

        with (patch("payments.razorpay.is_configured", return_value=True),
              patch("payments.razorpay.create_order", side_effect=RazorpayError("Unavailable"))):
            with self.assertRaises(CheckoutError):
                create_checkout_session(customer=self.user, address_id=self.address.pk,
                                        existing_profile_purchase={"replacement_card_id": old.pk})
        self.assertEqual(old.replacement_checkouts.get().status, CheckoutSession.Status.FAILED)

        with (patch("payments.razorpay.is_configured", return_value=True),
              patch("payments.razorpay.create_order", return_value={"id": "order_replacement"}) as create,
              patch("payments.razorpay.checkout_state", return_value={"terminal": False})):
            checkout = self.checkout(old, "razorpay")
            closed = self.client.post(reverse("checkout-cancel"), {
                "checkout_id": checkout["checkout_id"], "checkout_token": checkout["checkout_token"],
            }, format="json")
            self.assertEqual(closed.data["data"], {"released": False, "status": "PENDING"})
            self.assertEqual(self.checkout(old, "razorpay")["checkout_id"], checkout["checkout_id"])
            self.assertEqual(create.call_count, 1)
            first, _ = fulfill_checkout("order_replacement", "pay_replacement", via="verify")
            second, _ = fulfill_checkout("order_replacement", "pay_replacement", via="webhook")
            self.assertEqual(first.order_id, second.order_id)
            self.assertEqual(Order.objects.filter(replacement_for=old).count(), 1)

    def test_legacy_review_keeps_its_existing_profile_destination(self):
        target = "https://www.google.com/maps?cid=2468"
        self.profile.google_review_url = target
        self.profile.google_review_business_name = "Legacy shop"
        self.profile.save(update_fields=["google_review_url", "google_review_business_name"])
        old = NfcCard.objects.create(user=self.user, uid="LEGACY-REVIEW", serial_number="LEGACY-REVIEW",
                                     status="ACTIVE", card_type="REVIEW")
        original = Order.objects.create(customer=self.user, amount=499, assigned_card=old,
                                        payment_status="PAID", payment_method="DUMMY")
        OrderItem.objects.create(order=original, product_id="PRD-NEXORA-GOOGLE-REVIEW", name="Review Card",
                                 card_type="REVIEW", qty=1, price=499)
        Transaction.objects.create(order=original, amount=499, status="PAID", method="DUMMY")
        self.assertEqual(self.mark(old).status_code, 200)
        order = self.pay(self.checkout(old))
        self.assertIsNone(order.recipients.get().repeat_source_id)
        card = self.assign(order, new_card={})
        programming = self.client.post(reverse("admin-card-programming", args=[card.pk]), {
            "confirmed": True, "readback_url": card.programming_url,
        }, format="json")
        self.assertEqual(programming.status_code, 200, programming.data)
        self.client.force_authenticate(self.user)
        self.assertEqual(self.activate(card).status_code, 200)
        self.assertEqual(self.scan(card, redirect=1)["Location"], target)
        self.assertEqual(self.scan(old).status_code, 404)
        workspace = self.client.get(reverse("customer-google-review")).data["data"]
        self.assertEqual([group["id"] for group in workspace["groups"]], ["legacy"])
        self.assertEqual({entry["id"] for entry in workspace["cards"]}, {old.pk, card.pk})

    def test_additional_digital_card_replacement_keeps_the_original_configuration(self):
        original, = self.make_slots("CUSTOM", ["ACTIVE"])
        additional, = self.make_slots("CUSTOM", ["INACTIVE"], repeat_source=original)
        latest, = self.make_slots("CUSTOM", ["ACTIVE"], repeat_source=additional)
        self.assertEqual(self.mark(latest.assigned_card).status_code, 200)
        quote = self.quote(latest.assigned_card).data["data"]["replacement"]
        self.assertEqual(quote["configuration"], "INDIVIDUAL")
        self.assertEqual(quote["original_order_number"], latest.order.order_number)
        order = self.pay(self.checkout(latest.assigned_card))
        self.assertEqual(order.recipients.get().repeat_source_id, original.pk)
        self.assertIsNotNone(self.assign(order, new_card={}))

    def test_only_admin_can_explicitly_restore_an_unreplaced_card(self):
        row, = self.make_slots("CUSTOM", ["LOST"])
        card = row.assigned_card
        route = reverse("nfc-cards-admin-activate", args=[card.pk])
        self.assertEqual(self.client.post(route, {"restore_lost": True}, format="json").status_code, 403)
        self.client.force_authenticate(self.admin)
        self.assertEqual(self.client.delete(reverse("admin-card-detail", args=[card.pk])).status_code, 409)
        self.assertEqual(self.client.post(route).status_code, 409)
        self.assertEqual(self.client.post(route, {"restore_lost": True}, format="json").status_code, 200)
        self.assertEqual(self.scan(card).status_code, 200)


@override_settings(DUMMY_PAYMENTS_ENABLED=True, BREVO_API_KEY="", EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class ConcurrentCardReplacementTests(TransactionTestCase):
    def setUp(self):
        self.user = make_user()
        setup_replacement_fixture(self)
        patch_pincode_directory(self)

    def test_parallel_checkout_and_payment_use_one_session_and_paid_order(self):
        row, = paid_card_slots(self.user, self.user, "CUSTOM", ["LOST"])
        row.profile = self.profile
        row.save(update_fields=["profile"])

        def request(create):
            close_old_connections()
            try:
                return create()
            except CheckoutError as error:
                return error
            finally:
                close_old_connections()

        def start():
            return create_checkout_session(customer=self.user, provider="DUMMY", address_id=self.address.pk,
                                           existing_profile_purchase={"replacement_card_id": row.assigned_card_id})

        with patch("orders.signals.send_order_confirmation_email"), ThreadPoolExecutor(max_workers=2) as workers:
            first, second = list(workers.map(request, [start, start]))
            self.assertIsInstance(first, CheckoutSession)
            self.assertIsInstance(second, CheckoutSession)
            self.assertEqual(first.pk, second.pk)
            def pay():
                return confirm_dummy_payment(first.public_id)[0].order_id

            paid = list(workers.map(request, [pay, pay]))
        self.assertEqual(paid, [paid[0], paid[0]])
        self.assertIsInstance(paid[0], int)
        self.assertEqual(Order.objects.filter(replacement_for_id=row.assigned_card_id).count(), 1)
