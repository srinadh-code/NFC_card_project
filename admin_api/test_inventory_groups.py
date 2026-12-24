from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from rest_framework.test import APITestCase

from admin_api import test_card_fulfilment as fixtures
from accounts.models import User
from common.test_utils import make_user
from nfc_cards.models import NfcCard
from orders.models import RepeatPurchaseConsent
from profiles.models import Profile


class InventoryGroupingTests(APITestCase):
    setUp = fixtures.CardFulfilmentTests.setUp
    order = fixtures.CardFulfilmentTests.order
    post = fixtures.CardFulfilmentTests.post

    def listing(self, **params):
        response = self.client.get(reverse("admin-cards"), params)
        self.assertEqual(response.status_code, 200, response.data)
        return response.data

    def assigned(self, groups):
        order = self.order(groups)
        response = self.post(order)
        self.assertEqual(response.status_code, 200, response.data)
        return order

    def test_two_shared_profiles_with_identical_names_stay_separate(self):
        orders = [self.assigned([("SHARED", 3, "CUSTOM")]) for _ in range(2)]
        User.objects.filter(pk__in=[order.recipients.first().user_id for order in orders]).update(full_name="Same Name")
        data = self.listing(view="profiles")
        self.assertEqual(data["pagination"]["count"], 2)
        self.assertEqual(data["inventory_summary"], {"total": 6, "active": 0, "inactive": 0, "lost": 0,
                                                    "shared": 6, "individual": 0, "existing": 0, "review": 0, "unassigned": 0})
        self.assertEqual(len({group["profile_id"] for group in data["data"]}), 2)
        for group in data["data"]:
            self.assertEqual(group["total_cards"], 3)
            self.assertEqual(group["customer_name"], "Same Name")
            members = self.listing(group_key=group["key"])
            self.assertEqual(len(members["data"]), 3)
            self.assertEqual({row["profile_id"] for row in members["data"]}, {group["profile_id"]})

    def test_individual_shared_unassigned_review_and_legacy_are_not_conflated(self):
        self.assigned([("SHARED", 3, "CUSTOM"), ("INDIVIDUAL", 2, "CUSTOM"), ("INDIVIDUAL", 1, "REVIEW")])
        NfcCard.objects.create(uid="INVENTORY", serial_number="INVENTORY", card_type="REVIEW")
        owner = make_user("legacy-card@example.com")
        profile = Profile.ensure_for_user(owner)
        NfcCard.objects.create(uid="LEGACY", serial_number="LEGACY", user=owner, status="INACTIVE")
        missing_profile = make_user("missing-profile@example.com")
        NfcCard.objects.create(uid="NO-PROFILE", serial_number="NO-PROFILE", user=missing_profile, status="LOST")
        data = self.listing()
        self.assertEqual(data["inventory_summary"], {"total": 9, "active": 0, "inactive": 1, "lost": 1,
                                                    "shared": 3, "individual": 2, "existing": 0, "review": 2, "unassigned": 1})
        by_uid = {row["uid"]: row for row in data["data"]}
        self.assertEqual((by_uid["INVENTORY"]["profile_id"], by_uid["INVENTORY"]["configuration"]), (None, "UNASSIGNED"))
        self.assertEqual((by_uid["LEGACY"]["profile_id"], by_uid["LEGACY"]["configuration"]), (profile.pk, "LEGACY"))
        self.assertEqual(by_uid["NO-PROFILE"]["group_key"], "legacy")
        review = next(row for row in data["data"] if row["configuration"] == "REVIEW_INDIVIDUAL")
        self.assertIsNone(review["profile_id"])
        self.assertEqual({row["id"] for row in self.listing(card_type="REVIEW")["data"]}, {review["id"], by_uid["INVENTORY"]["id"]})
        self.assertEqual(self.listing(configuration="UNASSIGNED")["data"][0]["id"], by_uid["INVENTORY"]["id"])
        grouped = self.listing(view="profiles")
        self.assertTrue({review["group_key"], "unassigned", "legacy"}.issubset({group["key"] for group in grouped["data"]}))
        self.assertEqual(grouped["profile_count"], 4)
        self.assertEqual(sum(group["matching_cards"] for group in grouped["data"]), 9)

    def test_repeat_purchases_keep_original_configuration_in_the_same_profile(self):
        for mode in ("SHARED", "INDIVIDUAL"):
            original = self.assigned([(mode, 3 if mode == "SHARED" else 1, "CUSTOM")])
            source = original.recipients.first()
            RepeatPurchaseConsent.objects.create(source_order=original, profile=source.profile)
            repeat = self.order([("SHARED", 2, "CUSTOM")])
            repeat.items.update(repeat_source=source)
            repeat.recipients.update(user=source.user, profile=source.profile, email=source.email, repeat_source=source)
            self.assertEqual(self.post(repeat).status_code, 200)
            data = self.listing(group_key=f"profile:{source.profile_id}")
            expected = {mode: original.recipients.count(), "EXISTING": 2}
            self.assertEqual(data["groups"][0]["configuration_counts"], expected)
            self.assertEqual(len({card["profile_id"] for card in data["data"]}), 1)
            self.assertEqual({card["configuration"] for card in data["data"]}, {mode, "EXISTING"})
            grouped = self.listing(view="profiles", group_key=f"profile:{source.profile_id}")
            self.assertEqual(grouped["pagination"]["count"], 1)
            self.assertEqual(grouped["data"][0]["total_cards"], sum(expected.values()))

    def test_all_cards_return_shared_original_additional_and_review_as_three_rows(self):
        source = self.assigned([("SHARED", 1, "CUSTOM")]).recipients.first()
        RepeatPurchaseConsent.objects.create(source_order=source.order, profile=source.profile)
        repeat = self.order([("SHARED", 1, "CUSTOM")])
        repeat.items.update(repeat_source=source)
        repeat.recipients.update(user=source.user, profile=source.profile, email=source.email, repeat_source=source)
        self.assertEqual(self.post(repeat).status_code, 200)
        review = self.order([("INDIVIDUAL", 1, "REVIEW")])
        review.recipients.update(user=source.user, email=source.email, profile=None)
        self.assertEqual(self.post(review).status_code, 200)

        data = self.listing()
        self.assertEqual(data["inventory_summary"], {"total": 3, "active": 0, "inactive": 0, "lost": 0,
                                                    "shared": 1, "individual": 0, "existing": 1, "review": 1, "unassigned": 0})
        self.assertEqual(data["pagination"]["count"], 3)
        self.assertCountEqual([row["id"] for row in data["data"]], NfcCard.objects.values_list("pk", flat=True))
        by_configuration = {row["configuration"]: row for row in data["data"]}
        self.assertEqual(set(by_configuration), {"SHARED", "EXISTING", "REVIEW_INDIVIDUAL"})
        profile_key = f"profile:{source.profile_id}"
        self.assertEqual(by_configuration["SHARED"]["group_key"], profile_key)
        self.assertEqual(by_configuration["EXISTING"]["group_key"], profile_key)
        self.assertTrue(by_configuration["REVIEW_INDIVIDUAL"]["group_key"].startswith("review:"))
        for view in ("cards", "profiles"):
            filtered = self.listing(view=view, configuration="EXISTING", group_key=profile_key)
            self.assertEqual(filtered["inventory_summary"], data["inventory_summary"])
            group = filtered["groups"][0]
            self.assertEqual((group["matching_cards"], group["total_cards"]), (1, 2))

    def test_group_totals_and_status_counts_span_nested_card_pages_and_filters(self):
        order = self.assigned([("SHARED", 10, "CUSTOM")])
        cards = list(NfcCard.objects.order_by("pk"))
        NfcCard.objects.filter(pk__in=[card.pk for card in cards[:3]]).update(status="ACTIVE")
        NfcCard.objects.filter(pk=cards[3].pk).update(status="BLOCKED")
        profile_id = order.recipients.first().profile_id
        key = f"profile:{profile_id}"
        first = self.listing(page_size=2, group_key=key)
        second = self.listing(page_size=2, page=2, group_key=key)
        self.assertEqual(first["groups"][0]["total_cards"], 10)
        self.assertEqual(first["groups"][0]["matching_cards"], 10)
        self.assertFalse({card["id"] for card in first["data"]} & {card["id"] for card in second["data"]})
        filtered = self.listing(status="ACTIVE", group_key=key, page_size=1)
        self.assertEqual(filtered["pagination"]["count"], 3)
        self.assertEqual(filtered["groups"][0]["matching_cards"], 3)
        self.assertEqual(filtered["groups"][0]["total_cards"], 10)
        self.assertEqual(filtered["groups"][0]["status_counts"], {"ACTIVE": 3, "ASSIGNED": 6, "BLOCKED": 1})
        self.assertEqual(filtered["groups"][0]["matching_status_counts"], {"ACTIVE": 3})
        grouped = self.listing(view="profiles", status="ACTIVE", configuration="SHARED")
        self.assertEqual(grouped["data"][0]["matching_cards"], 3)
        self.assertEqual(grouped["data"][0]["total_cards"], 10)

    def test_group_pagination_pages_groups_and_nested_search_pages_cards(self):
        for _ in range(11):
            self.assigned([("SHARED", 1, "CUSTOM")])
        first = self.listing(view="profiles")
        second = self.listing(view="profiles", page=2)
        self.assertEqual(first["pagination"]["count"], 11)
        self.assertEqual(len(first["data"]), 10)
        self.assertEqual(len(second["data"]), 1)
        self.assertFalse({group["key"] for group in first["data"]} & {group["key"] for group in second["data"]})
        self.assertEqual(first["inventory_summary"]["total"], 11)

    def test_search_configuration_status_and_profile_filters_work_together(self):
        order = self.assigned([("SHARED", 3, "CUSTOM")])
        slot = order.recipients.first()
        card = slot.assigned_card
        card.status = "ACTIVE"
        card.save()
        for search in (str(card.pk), card.uid, card.serial_number, slot.user.email, str(slot.profile_id), order.order_number):
            data = self.listing(search=search, status="ACTIVE", configuration="SHARED")
            self.assertIn(card.pk, {row["id"] for row in data["data"]})
            self.assertEqual(data["inventory_summary"], {"total": 3, "active": 1, "inactive": 0, "lost": 0,
                                                        "shared": 3, "individual": 0, "existing": 0, "review": 0, "unassigned": 0})
        self.assertEqual(self.listing(configuration="INDIVIDUAL")["pagination"]["count"], 0)
        self.assertEqual(self.listing(configuration="SHARED", search=card.uid)["groups"][0]["matching_cards"], 1)

    def test_query_count_is_bounded_when_page_contains_more_cards_and_profiles(self):
        self.assigned([("INDIVIDUAL", 5, "CUSTOM")])
        with CaptureQueriesContext(connection) as small:
            self.listing(page_size=1)
        with CaptureQueriesContext(connection) as large:
            self.listing(page_size=100)
        self.assertEqual(len(small), len(large))
        self.assertLessEqual(len(large), 10)

    def test_alias_compatibility_permissions_and_reads_do_not_change_records(self):
        self.assigned([("SHARED", 3, "CUSTOM")])
        before = list(NfcCard.objects.order_by("pk").values())
        for view in ("cards", "profiles"):
            response = self.client.get(reverse("nfc-cards-admin-list-create"), {"view": view})
            self.assertEqual(response.status_code, 200, response.data)
            self.assertIn("pagination", response.data)
        self.assertEqual(list(NfcCard.objects.order_by("pk").values()), before)
        self.client.force_authenticate(self.buyer)
        self.assertEqual(self.client.get(reverse("admin-cards"), {"view": "profiles"}).status_code, 403)
        self.client.force_authenticate(None)
        self.assertEqual(self.client.get(reverse("admin-cards")).status_code, 401)
