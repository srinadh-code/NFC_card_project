from django.urls import reverse
from rest_framework.test import APITestCase

from admin_api import test_card_fulfilment as fixtures
from common.templates import templates_for_plan
from common.test_utils import make_user
from nfc_cards.models import NfcCard
from orders.models import Order, OrderItem, RepeatPurchaseConsent
from orders.services import get_allowed_templates, resolve_customer_plan
from profiles.models import Profile


class TemplateEntitlementTests(APITestCase):
    setUp = fixtures.CardFulfilmentTests.setUp
    order = fixtures.CardFulfilmentTests.order
    post = fixtures.CardFulfilmentTests.post

    def assert_custom(self, user):
        self.assertEqual(resolve_customer_plan(user), "custom")
        self.assertCountEqual(get_allowed_templates(user), templates_for_plan("custom"))
        self.client.force_authenticate(user)
        response = self.client.get(reverse("profile-me"))
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["data"]["plan"], "custom")
        self.assertCountEqual(response.data["data"]["available_templates"], templates_for_plan("custom"))

    def test_reported_active_custom_card_1133_without_personal_purchases(self):
        owner = make_user("card-owner@example.com")
        Profile.ensure_for_user(owner)
        NfcCard.objects.create(uid="1133", serial_number="REPORT-1133", card_type="CUSTOM", user=owner, status="ACTIVE")
        self.client.force_authenticate(owner)
        mine = self.client.get(reverse("nfc-my-card"))
        self.assertEqual(mine.data["data"][0]["uid"], "1133")
        self.assertFalse(Order.objects.filter(customer=owner).exists())
        self.assert_custom(owner)

    def test_individual_recipients_of_newly_registered_cards_get_their_own_entitlement(self):
        for qty in (1, 2, 5):
            self.client.force_authenticate(self.admin)
            order = self.order([("INDIVIDUAL", qty, "CUSTOM")])
            response = self.post(order)
            self.assertEqual(response.status_code, 200, response.data)
            for slot in order.recipients.select_related("user"):
                self.assert_custom(slot.user)
                self.assertFalse(Order.objects.filter(customer=slot.user).exists())
        self.assertNotIn("luxury", get_allowed_templates(self.buyer))

    def test_shared_profile_selection_persists_and_is_returned_for_every_linked_card(self):
        order = self.order([("SHARED", 3, "CUSTOM")])
        self.assertEqual(self.post(order).status_code, 200)
        slot = order.recipients.first()
        self.assert_custom(slot.user)
        for template in ("luxury", "future", "nature"):
            response = self.client.patch(reverse("profile-me"), {"selected_template": template}, format="json")
            self.assertEqual(response.status_code, 200, response.data)
            self.client.force_authenticate(None)
            public = self.client.get(reverse("profile-public", args=[slot.profile.username]))
            self.assertEqual(public.data["data"]["selected_template"], template)
            self.client.force_authenticate(type(slot.user).objects.get(pk=slot.user_id))
            saved = self.client.get(reverse("profile-me"))
            self.assertEqual(saved.data["data"]["selected_template"], template)
        for card in NfcCard.objects.filter(user=slot.user):
            resolved = self.client.get(reverse("nfc-cards-resolve", args=[card.uid]))
            self.assertEqual(resolved.data["data"]["redirect_url"], slot.profile.public_url_path)
        self.assertEqual(Profile.objects.filter(user=slot.user).count(), 1)

    def test_authorized_repeat_purchase_reuses_existing_template_and_profile(self):
        original = self.order([("SHARED", 1, "CUSTOM")])
        self.assertEqual(self.post(original).status_code, 200)
        source = original.recipients.first()
        self.assert_custom(source.user)
        self.client.patch(reverse("profile-me"), {"selected_template": "future"}, format="json")
        RepeatPurchaseConsent.objects.create(source_order=original, profile=source.profile)
        repeat = self.order([("SHARED", 3, "CUSTOM")])
        repeat.items.update(repeat_source=source)
        repeat.recipients.update(user=source.user, profile=source.profile, email=source.email, repeat_source=source)
        self.client.force_authenticate(self.admin)
        response = self.post(repeat)
        self.assertEqual(response.status_code, 200, response.data)
        self.assert_custom(source.user)
        source.profile.refresh_from_db()
        self.assertEqual(source.profile.selected_template, "future")
        self.assertEqual(NfcCard.objects.filter(user=source.user).count(), 4)

    def test_inventory_assignment_activation_and_deactivation_keep_product_entitlement(self):
        order = self.order([("INDIVIDUAL", 1, "CUSTOM")])
        slot = order.recipients.first()
        card = NfcCard.objects.create(uid="INVENTORY-CUSTOM", serial_number="INVENTORY-CUSTOM")
        self.assertEqual(self.post(order, [{"recipient_id": slot.pk, "card_id": card.pk}]).status_code, 200)
        self.assert_custom(slot.user)
        self.assertEqual(self.client.post(reverse("nfc-cards-activate-assigned", args=[card.pk])).status_code, 200)
        self.assert_custom(slot.user)
        self.assertEqual(self.client.post(reverse("nfc-deactivate"), {"uid": card.uid}, format="json").status_code, 200)
        self.assert_custom(slot.user)

    def test_paid_recipient_allocation_unlocks_before_physical_assignment(self):
        order = self.order([("SHARED", 3, "CUSTOM")])
        self.assert_custom(order.recipients.first().user)

    def test_unpaid_cancelled_refunded_and_review_only_do_not_unlock_custom_templates(self):
        for state in ("PENDING", "CANCELLED", "REFUNDED", "REVIEW"):
            order = self.order([("INDIVIDUAL", 1, "REVIEW" if state == "REVIEW" else "CUSTOM")])
            slot = order.recipients.first()
            if state == "CANCELLED":
                order.status = state
            elif state in ("PENDING", "REFUNDED"):
                order.payment_status = state
            order.save()
            if state == "REVIEW":
                NfcCard.objects.create(uid="REVIEW-ONLY", serial_number="REVIEW-ONLY", card_type="REVIEW", user=slot.user, status="ACTIVE")
            self.assertNotIn("luxury", get_allowed_templates(slot.user))
            self.client.force_authenticate(slot.user)
            response = self.client.patch(reverse("profile-me"), {"selected_template": "luxury"}, format="json")
            self.assertEqual(response.status_code, 400, response.data)
            slot.profile.refresh_from_db()
            self.assertEqual(slot.profile.selected_template, "classic")

    def test_no_purchase_wooden_and_purchaser_for_others_do_not_unlock_custom(self):
        user = make_user("no-custom@example.com")
        self.assertNotIn("luxury", get_allowed_templates(user))
        NfcCard.objects.create(uid="WOODEN", serial_number="WOODEN", card_type="WOODEN", user=user, status="ACTIVE")
        self.assertNotIn("luxury", get_allowed_templates(user))
        self.order([("SHARED", 3, "CUSTOM")])
        self.assertNotIn("luxury", get_allowed_templates(self.buyer))
        self.client.force_authenticate(self.buyer)
        self.assertEqual(self.client.patch(reverse("profile-me"), {"selected_template": "luxury"}, format="json").status_code, 403)

    def test_review_recipient_in_mixed_order_cannot_inherit_another_recipients_custom_tier(self):
        order = self.order([("INDIVIDUAL", 1, "CUSTOM"), ("INDIVIDUAL", 1, "REVIEW")])
        self.assertEqual(self.post(order).status_code, 200)
        custom, review = list(order.recipients.order_by("pk"))
        self.assert_custom(custom.user)
        self.assertNotIn("luxury", get_allowed_templates(review.user))
        self.client.force_authenticate(review.user)
        response = self.client.patch(reverse("profile-me"), {"selected_template": "luxury"}, format="json")
        self.assertEqual(response.status_code, 400, response.data)

    def test_unambiguous_historical_paid_purchase_without_recipient_rows_is_preserved(self):
        user = make_user("legacy-buyer@example.com")
        order = Order.objects.create(customer=user, amount="10", payment_method="DUMMY", payment_status="PAID")
        OrderItem.objects.create(order=order, product_id="CUSTOM", name="Custom", card_type="CUSTOM", qty=1, price="10")
        self.assert_custom(user)
