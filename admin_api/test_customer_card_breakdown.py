from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from rest_framework.test import APITestCase

from admin_api import test_card_fulfilment as fixtures
from nfc_cards.models import NfcCard
from orders.models import RepeatPurchaseConsent


class CustomerCardBreakdownTests(APITestCase):
    setUp = fixtures.CardFulfilmentTests.setUp
    order = fixtures.CardFulfilmentTests.order
    post = fixtures.CardFulfilmentTests.post

    def assign(self, order):
        response = self.post(order)
        self.assertEqual(response.status_code, 200, response.data)

    def customer_row(self, customer, route="admin-customers"):
        response = self.client.get(reverse(route), {"search": customer.email})
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual([row["id"] for row in response.data["data"]], [customer.pk])
        return response.data["data"][0]

    def assert_counts(self, row, digital, review, *, allocations, active):
        breakdown = row["assigned_card_breakdown"]
        for product, expected in (("digital_profile", digital), ("google_review", review)):
            self.assertEqual(breakdown[product]["configurations"], expected)
            self.assertEqual(breakdown[product]["total"], sum(expected.values()))
        self.assertEqual(row["card_count"], sum(digital.values()) + sum(review.values()))
        self.assertEqual(row["activated_card_count"], active)
        self.assertEqual(row["recipient_allocation_count"], allocations)
        return breakdown

    def test_shared_digital_and_individual_review_cards_owned_by_purchaser(self):
        order = self.order([("SHARED", 3, "WOODEN")])
        profile = order.recipients.first().profile
        owner = profile.user
        order.customer = owner
        order.save(update_fields=["customer"])
        self.assign(order)
        review = self.order([("INDIVIDUAL", 1, "REVIEW")], owner=owner)
        review.recipients.update(user=owner, profile=None, email=owner.email)
        self.assign(review)
        owner.nfc_cards.filter(card_type="WOODEN").update(status=NfcCard.Status.ACTIVE)

        row = self.customer_row(owner, route="profile-admin-customers")
        breakdown = self.assert_counts(row, {"SHARED": 3}, {"REVIEW_INDIVIDUAL": 1}, allocations=4, active=3)
        self.assertEqual(breakdown["digital_profile"]["profile_ids"], [profile.pk])
        self.assertEqual(breakdown["google_review"]["review_group_ids"], [str(review.recipients.first().pk)])

    def test_repeat_purchase_preserves_the_original_individual_card_without_double_counting(self):
        original = self.order([("INDIVIDUAL", 1, "CUSTOM")])
        self.assign(original)
        source = original.recipients.first()
        RepeatPurchaseConsent.objects.create(source_order=original, profile=source.profile)
        repeat = self.order([("SHARED", 3, "CUSTOM")])
        repeat.items.update(repeat_source=source)
        repeat.recipients.update(user=source.user, profile=source.profile, email=source.email, repeat_source=source)
        self.assign(repeat)
        original.assigned_card = source.assigned_card
        original.save(update_fields=["assigned_card"])

        row = self.customer_row(source.user)
        breakdown = self.assert_counts(row, {"INDIVIDUAL": 1, "EXISTING": 3}, {}, allocations=4, active=0)
        self.assertEqual(breakdown["digital_profile"]["profile_ids"], [source.profile_id])
        detail = self.client.get(reverse("profile-admin-customer-detail", args=[source.user_id])).data["data"]
        self.assertEqual(detail["assigned_card_breakdown"], breakdown)
        self.assertEqual(len(detail["cards"]), 4)

    def test_multiple_review_configurations_and_legacy_cards(self):
        shared = self.order([("SHARED", 5, "REVIEW")])
        owner = shared.recipients.first().user
        self.assign(shared)
        group_ids = [str(shared.recipients.first().pk)]
        for _ in range(2):
            individual = self.order([("INDIVIDUAL", 1, "REVIEW")])
            self.assign(individual)
            slot = individual.recipients.first()
            # Represent historical data with several Review purchases on one account.
            NfcCard.objects.filter(pk=slot.assigned_card_id).update(user=owner)
            individual.recipients.update(user=owner, profile=None, email=owner.email)
            group_ids.append(str(slot.pk))

        row = self.customer_row(owner)
        breakdown = self.assert_counts(row, {}, {"REVIEW_INDIVIDUAL": 2, "REVIEW_SHARED": 5}, allocations=7, active=0)
        self.assertCountEqual(breakdown["google_review"]["review_group_ids"], group_ids)

        NfcCard.objects.create(user=owner, card_type="REVIEW", uid="legacy-review", serial_number="legacy-review", status="LOST")
        NfcCard.objects.create(user=owner, card_type="CUSTOM", uid="legacy-digital", serial_number="legacy-digital", status="ACTIVE")
        row = self.customer_row(owner)
        breakdown = self.assert_counts(row, {"LEGACY": 1}, {"REVIEW_INDIVIDUAL": 2, "REVIEW_SHARED": 5, "LEGACY": 1}, allocations=7, active=1)
        self.assertCountEqual(breakdown["google_review"]["review_group_ids"], [*group_ids, f"legacy:{owner.pk}"])

    def test_pending_allocations_and_unowned_inventory_do_not_count_as_assigned(self):
        order = self.order([("SHARED", 3, "CUSTOM")])
        NfcCard.objects.create(uid="unowned", serial_number="unowned")
        row = self.customer_row(order.recipients.first().user)
        breakdown = self.assert_counts(row, {}, {}, allocations=3, active=0)
        self.assertEqual(breakdown["digital_profile"]["profile_ids"], [])
        self.assertEqual(breakdown["google_review"]["review_group_ids"], [])

    def test_query_count_does_not_grow_with_customers_or_legacy_recipient_slots(self):
        for _ in range(4):
            order = self.order([("INDIVIDUAL", 1, "REVIEW")])
            self.assign(order)
            order.recipients.update(card_type="")  # Historical slots resolve from the prefetched items.

        with CaptureQueriesContext(connection) as small:
            first = self.client.get(reverse("admin-customers"), {"page_size": 1})
        with CaptureQueriesContext(connection) as large:
            all_rows = self.client.get(reverse("admin-customers"), {"page_size": 10})

        self.assertEqual(first.status_code, 200)
        self.assertEqual(all_rows.status_code, 200)
        self.assertEqual(len(first.data["data"]), 1)
        self.assertEqual(len(all_rows.data["data"]), 4)
        for row in all_rows.data["data"]:
            self.assert_counts(row, {}, {"REVIEW_INDIVIDUAL": 1}, allocations=1, active=0)
        self.assertEqual(len(small), len(large))
        self.assertLessEqual(len(large), 10)
