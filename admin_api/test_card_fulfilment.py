"""Isolated paid-entitlement, atomic batch and programming regressions."""
import uuid
from unittest.mock import patch

from django.core import mail
from django.db import IntegrityError, transaction
from django.test import override_settings
from django.test import TransactionTestCase, skipUnlessDBFeature
from django.urls import reverse
from rest_framework.test import APITestCase

from accounts.models import User
from accounts.onboarding import CARD_ASSIGNMENT_SUBJECT
from common.test_utils import make_user
from nfc_cards.fulfilment import profile_fulfilments
from nfc_cards.models import NfcCard
from orders.models import Order, OrderItem, OrderRecipient, RecipientEmailAllocation, RepeatPurchaseConsent, Transaction
from profiles.models import Profile


@override_settings(PUBLIC_NFC_BASE_URL="https://cards.example.com", EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
                   BREVO_API_KEY="", ONBOARDING_EMAIL_SYNC=True)
class CardFulfilmentTests(APITestCase):
    def setUp(self):
        self.admin = make_user(email="admin@example.com", role=User.Role.ADMIN, is_staff=True)
        self.buyer = make_user(email="buyer@example.com")
        self.client.force_authenticate(self.admin)

    def order(self, groups, *, owner=None, paid=True, ledger=True):
        order = Order.objects.create(customer=owner or self.buyer, amount="100", payment_method="DUMMY",
                                     payment_status="PAID" if paid else "PENDING", purchaser_name="Buyer")
        if ledger:
            Transaction.objects.create(order=order, amount="100", method="DUMMY", status="PAID")
        for index, (mode, qty, card_type) in enumerate(groups):
            OrderItem.objects.create(order=order, name=f"{card_type} card", product_id=card_type, card_type=card_type,
                                     profile_configuration=mode, qty=qty, price="10", color="Black")
            common = make_user(email=f"shared-{order.pk}-{index}@example.com") if mode == "SHARED" else None
            for number in range(qty):
                user = common or make_user(email=f"recipient-{order.pk}-{index}-{number}@example.com")
                profile = Profile.ensure_for_user(user)
                OrderRecipient.objects.create(order=order, name=user.full_name or user.email, email=user.email,
                                              user=user, profile=profile, card_type=card_type,
                                              profile_configuration=mode, shared_group=str(index) if common else "")
        return order

    def post(self, order, rows=None, **extra):
        if rows is None:
            rows = [{"recipient_id": row.pk, "new_card": {}} for row in order.recipients.order_by("pk")]
        return self.client.post(reverse("admin-order-fulfilment", args=[order.pk]),
                                {"request_id": str(uuid.uuid4()), "cards": rows, **extra}, format="json")

    def detail(self, order):
        return self.client.get(reverse("admin-order-fulfilment", args=[order.pk])).data["data"]

    def test_individual_one_two_and_five_cards_use_their_respective_owners(self):
        for qty in (1, 2, 5):
            with self.subTest(qty=qty):
                order = self.order([("INDIVIDUAL", qty, "CUSTOM")])
                response = self.post(order)
                self.assertEqual(response.status_code, 200, response.data)
                self.assertEqual((response.data["data"]["assigned"], response.data["data"]["remaining"]), (qty, 0))
                for row in order.recipients.select_related("assigned_card", "profile"):
                    self.assertEqual(row.assigned_card.user_id, row.user_id)
                    self.assertEqual(row.profile.user_id, row.user_id)
                    stats = profile_fulfilments([row.profile])[row.profile_id]
                    self.assertEqual((stats["purchased"], stats["assigned"], stats["remaining"]), (1, 1, 0))

    def test_shared_three_five_ten_partial_then_remaining_without_new_identities(self):
        for qty in (3, 5, 10):
            with self.subTest(qty=qty):
                order = self.order([("SHARED", qty, "CUSTOM")])
                before = (User.objects.count(), Profile.objects.count(), RecipientEmailAllocation.objects.count())
                rows = list(order.recipients.all())
                response = self.post(order, [{"recipient_id": row.pk, "new_card": {}} for row in rows[:2]])
                self.assertEqual(response.status_code, 200, response.data)
                self.assertEqual(response.data["data"]["remaining"], qty - 2)
                response = self.post(order, [{"recipient_id": row.pk, "new_card": {}} for row in rows[2:]])
                self.assertEqual(response.status_code, 200, response.data)
                self.assertEqual(response.data["data"]["assigned"], qty)
                self.assertEqual(len(set(order.recipients.values_list("assigned_card__user_id", flat=True))), 1)
                self.assertEqual((User.objects.count(), Profile.objects.count(), RecipientEmailAllocation.objects.count()), before)
                self.client.force_authenticate(rows[0].user)
                mine = self.client.get(reverse("nfc-my-card"))
                self.assertEqual(len(mine.data["data"]), qty)
                self.client.force_authenticate(self.admin)

    def test_mixed_order_and_simultaneous_orders_keep_separate_groups(self):
        mixed = self.order([("SHARED", 5, "CUSTOM"), ("INDIVIDUAL", 2, "CUSTOM"), ("INDIVIDUAL", 1, "REVIEW")])
        separate = self.order([("INDIVIDUAL", 2, "CUSTOM")])
        detail = self.detail(mixed)
        self.assertEqual([group["purchased"] for group in detail["groups"]], [5, 2, 1])
        self.assertEqual([group["digital_profiles"] for group in detail["groups"]], [1, 2, 0])
        with self.captureOnCommitCallbacks(execute=True):
            self.assertEqual(self.post(mixed).status_code, 200)
        recipients = set(mixed.recipients.filter(card_type="CUSTOM").values_list("email", flat=True))
        self.assertCountEqual([message.to[0] for message in mail.outbox], recipients)
        self.assertTrue(all(message.subject == CARD_ASSIGNMENT_SUBJECT for message in mail.outbox))
        self.assertEqual(self.detail(separate)["assigned"], 0)
        profile = mixed.recipients.first().profile
        stats = profile_fulfilments([profile])[profile.pk]
        self.assertEqual(stats["purchased"], 5)

    def test_repeat_purchase_reuses_profile_and_leaves_previous_cards_unchanged(self):
        original = self.order([("SHARED", 5, "CUSTOM")])
        self.assertEqual(self.post(original).status_code, 200)
        source = original.recipients.first()
        RepeatPurchaseConsent.objects.create(source_order=original, profile=source.profile)
        previous_cards = set(original.recipients.values_list("assigned_card_id", flat=True))
        repeat = self.order([("SHARED", 3, "CUSTOM")])
        repeat.items.update(repeat_source=source)
        repeat.recipients.update(user=source.user, profile=source.profile, email=source.email, repeat_source=source)
        before = (User.objects.count(), Profile.objects.count(), RecipientEmailAllocation.objects.count())
        path = source.profile.public_url_path
        with self.captureOnCommitCallbacks(execute=True):
            response = self.post(repeat)
        self.assertEqual(response.status_code, 200, response.data)
        message, = mail.outbox
        self.assertEqual((message.to, message.subject), ([source.email], CARD_ASSIGNMENT_SUBJECT))
        source.profile.refresh_from_db()
        self.assertEqual(source.profile.public_url_path, path)
        self.assertEqual(set(original.recipients.values_list("assigned_card_id", flat=True)), previous_cards)
        self.assertEqual((User.objects.count(), Profile.objects.count(), RecipientEmailAllocation.objects.count()), before)
        stats = profile_fulfilments([source.profile])[source.profile_id]
        self.assertEqual((stats["purchased"], stats["assigned"], stats["remaining"]), (8, 8, 0))
        self.assertEqual(stats["configurations"], ["EXISTING", "SHARED"])
        self.assertEqual({entry["id"] for entry in stats["orders"]}, {original.pk, repeat.pk})
        self.client.force_authenticate(source.user)
        self.assertEqual(len(self.client.get(reverse("nfc-my-card")).data["data"]), 8)

    def test_invalid_repeat_authorization_rolls_back_the_batch(self):
        original = self.order([("SHARED", 1, "CUSTOM")])
        source = original.recipients.first()
        repeat = self.order([("SHARED", 2, "CUSTOM")])
        repeat.items.update(repeat_source=source)
        repeat.recipients.update(user=source.user, profile=source.profile, email=source.email, repeat_source=source)
        self.assertEqual(self.post(repeat).status_code, 400)
        self.assertEqual(NfcCard.objects.count(), 0)

    def test_existing_inventory_and_retry_cannot_consume_extra_slots(self):
        order = self.order([("SHARED", 2, "CUSTOM")])
        slot = order.recipients.first()
        card = NfcCard.objects.create(uid="inventory", serial_number="inventory")
        rows = [{"recipient_id": slot.pk, "card_id": card.pk}]
        self.assertEqual(self.post(order, rows).status_code, 200)
        self.assertEqual(self.post(order, rows).status_code, 200)
        self.assertEqual(NfcCard.objects.count(), 1)
        self.assertEqual(self.detail(order)["assigned"], 1)

    def test_generated_registration_retry_is_idempotent_even_after_activation(self):
        order = self.order([("SHARED", 3, "CUSTOM")])
        request_id = str(uuid.uuid4())
        with self.captureOnCommitCallbacks(execute=True):
            self.assertEqual(self.post(order, request_id=request_id).status_code, 200)
        message, = mail.outbox
        self.assertEqual((message.to, message.subject), ([order.recipients.first().email], CARD_ASSIGNMENT_SUBJECT))
        self.assertIn("Your NFC Digital Business Cards have been successfully assigned", message.body)
        NfcCard.objects.update(status="ACTIVE")
        with self.captureOnCommitCallbacks(execute=True) as callbacks:
            self.assertEqual(self.post(order, request_id=request_id).status_code, 200)
        self.assertEqual(callbacks, [])
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(NfcCard.objects.count(), 3)
        self.assertEqual(set(NfcCard.objects.values_list("status", flat=True)), {"ACTIVE"})
        self.assertEqual(self.post(order).status_code, 400)
        self.assertEqual(NfcCard.objects.count(), 3)

    def test_whitespace_identifiers_use_the_existing_automatic_registration_behavior(self):
        order = self.order([("SHARED", 1, "CUSTOM")])
        response = self.post(order, [{"recipient_id": order.recipients.first().pk, "new_card": {"uid": "  ", "serial_number": "  "}}])
        self.assertEqual(response.status_code, 200, response.data)
        card = NfcCard.objects.get()
        self.assertTrue(card.uid.strip())
        self.assertTrue(card.serial_number.strip())

    def test_entire_batch_rolls_back_for_duplicate_casefolded_identifiers(self):
        order = self.order([("SHARED", 2, "CUSTOM")])
        slots = list(order.recipients.all())
        for key in ("uid", "serial_number"):
            rows = [{"recipient_id": row.pk, "new_card": {key: "DUPLICATE" if index == 0 else "duplicate"}} for index, row in enumerate(slots)]
            with self.captureOnCommitCallbacks(execute=True) as callbacks:
                self.assertEqual(self.post(order, rows).status_code, 400)
            self.assertEqual(callbacks, [])
            self.assertEqual(mail.outbox, [])
            self.assertEqual(NfcCard.objects.count(), 0)
            self.assertFalse(order.recipients.filter(assigned_card__isnull=False).exists())

    def test_casefold_uniqueness_is_also_enforced_by_database(self):
        NfcCard.objects.create(uid="CaseUID", serial_number="CaseSerial")
        for values in ({"uid": "caseuid", "serial_number": "Other"}, {"uid": "Other", "serial_number": "caseserial"}):
            with self.assertRaises(IntegrityError), transaction.atomic():
                NfcCard.objects.create(**values)

    def test_wrong_type_unavailable_duplicate_inventory_and_slot_tampering_are_rejected(self):
        order = self.order([("INDIVIDUAL", 2, "CUSTOM")])
        other = self.order([("INDIVIDUAL", 1, "CUSTOM")])
        slots = list(order.recipients.all())
        review = NfcCard.objects.create(uid="review", serial_number="review", card_type="REVIEW")
        cases = [
            [{"recipient_id": slots[0].pk, "card_id": review.pk}],
            [{"recipient_id": other.recipients.first().pk, "new_card": {}}],
            [{"recipient_id": slots[0].pk, "new_card": {}}, {"recipient_id": slots[0].pk, "new_card": {}}],
            [{"recipient_id": slots[0].pk, "new_card": {"customer_email": self.buyer.email}}],
        ]
        card = NfcCard.objects.create(uid="available", serial_number="available")
        cases.append([{"recipient_id": row.pk, "card_id": card.pk} for row in slots])
        for rows in cases:
            self.assertEqual(self.post(order, rows).status_code, 400)
        card.status = "BLOCKED"
        card.save()
        self.assertEqual(self.post(order, [{"recipient_id": slots[0].pk, "card_id": card.pk}]).status_code, 400)
        self.assertEqual(self.post(order, [{"recipient_id": slots[0].pk, "new_card": {}}], profile_id=slots[1].profile_id).status_code, 400)
        self.assertEqual(self.detail(order)["assigned"], 0)

    def test_occupied_inventory_cannot_fulfil_another_order(self):
        order = self.order([("INDIVIDUAL", 1, "CUSTOM")])
        other = self.order([("INDIVIDUAL", 1, "CUSTOM")])
        self.assertEqual(self.post(order).status_code, 200)
        card = NfcCard.objects.get()
        self.assertEqual(self.post(other, [{"recipient_id": other.recipients.first().pk, "card_id": card.pk}]).status_code, 400)

    def test_paid_ledger_cancelled_refunded_and_over_entitlement_checks(self):
        for paid, ledger in ((False, True), (True, False)):
            order = self.order([("INDIVIDUAL", 1, "CUSTOM")], paid=paid, ledger=ledger)
            self.assertEqual(self.post(order).status_code, 400)
        for field, value in (("status", "CANCELLED"), ("payment_status", "REFUNDED")):
            order = self.order([("SHARED", 3, "CUSTOM")])
            setattr(order, field, value)
            order.save()
            self.assertEqual(self.post(order).status_code, 400)
            profile = order.recipients.first().profile
            self.assertEqual(profile_fulfilments([profile])[profile.pk]["purchased"], 0)
        order = self.order([("SHARED", 1, "CUSTOM")])
        slot = order.recipients.first()
        slot.pk = None
        slot.save()
        self.assertEqual(self.post(order).status_code, 400)

    def test_profile_counts_exclude_review_and_do_not_depend_on_activation(self):
        order = self.order([("SHARED", 3, "CUSTOM"), ("INDIVIDUAL", 1, "REVIEW")])
        self.assertEqual(self.post(order).status_code, 200)
        first = order.recipients.first()
        NfcCard.objects.filter(user=first.user).update(status="INACTIVE")
        response = self.client.get(reverse("admin-profile-detail", args=[first.profile_id]))
        stats = response.data["data"]["fulfilment"]
        self.assertEqual((stats["purchased"], stats["assigned"], stats["remaining"]), (3, 3, 0))
        self.assertTrue(all(card["status"] == "INACTIVE" for card in stats["cards"]))

    def test_selector_search_pagination_profile_context_and_completed_history(self):
        orders = [self.order([("SHARED", 1, "CUSTOM")]) for _ in range(11)]
        url = reverse("admin-card-assignment-orders")
        page = self.client.get(url)
        self.assertEqual(page.data["pagination"]["count"], 11)
        self.assertEqual(len(self.client.get(url, {"page": 2}).data["data"]), 1)
        target = orders[0]
        self.assertEqual(len(self.client.get(url, {"search": target.order_number}).data["data"]), 1)
        self.assertEqual(len(self.client.get(url, {"profile_id": target.recipients.first().profile_id}).data["data"]), 1)
        self.assertEqual(self.post(target).status_code, 200)
        self.assertEqual(len(self.client.get(url, {"search": target.order_number}).data["data"]), 0)
        self.assertEqual(self.detail(target)["assigned"], 1)

    def test_manual_programming_persists_without_activation_or_delivery_side_effects(self):
        order = self.order([("SHARED", 3, "CUSTOM")])
        self.assertEqual(self.post(order).status_code, 200)
        card = NfcCard.objects.first()
        url = reverse("admin-card-programming", args=[card.pk])
        self.assertEqual(self.client.post(url, {"confirmed": True}, format="json").status_code, 200)
        card.refresh_from_db()
        order.refresh_from_db()
        self.assertIsNotNone(card.programmed_at)
        self.assertEqual(card.status, "ASSIGNED")
        self.assertEqual(order.status, "PENDING")
        self.assertIsNone(card.activated_on)
        self.assertEqual(self.detail(order)["programmed"], 1)
        self.assertEqual(self.detail(order)["programming_remaining"], 2)
        self.assertEqual(self.client.post(url, {"confirmed": False}, format="json").status_code, 200)

    def test_inventory_selector_excludes_owned_linked_and_incompatible_cards(self):
        NfcCard.objects.create(uid="available", serial_number="available")
        NfcCard.objects.create(uid="review", serial_number="review", card_type="REVIEW")
        order = self.order([("INDIVIDUAL", 1, "CUSTOM")])
        self.assertEqual(self.post(order).status_code, 200)
        response = self.client.get(reverse("admin-cards"), {"available": "true", "card_type": "CUSTOM"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual([card["uid"] for card in response.data["data"]], ["available"])

    def test_programmed_card_uid_cannot_be_changed_through_inventory_edit(self):
        order = self.order([("INDIVIDUAL", 1, "CUSTOM")])
        self.assertEqual(self.post(order).status_code, 200)
        card = NfcCard.objects.get()
        original = card.programming_url
        self.client.post(reverse("admin-card-programming", args=[card.pk]), {"confirmed": True}, format="json")
        response = self.client.patch(reverse("admin-card-detail", args=[card.pk]), {"uid": "different"}, format="json")
        self.assertEqual(response.status_code, 400)
        card.refresh_from_db()
        self.assertEqual(card.programming_url, original)

    def test_historical_single_card_profile_counts_and_programming_history(self):
        profile = Profile.ensure_for_user(self.buyer)
        order = Order.objects.create(customer=self.buyer, amount="10", payment_method="DUMMY", payment_status="PAID")
        OrderItem.objects.create(order=order, name="Historical", product_id="CUSTOM", card_type="CUSTOM", color="Black", price="10", qty=1)
        Transaction.objects.create(order=order, amount="10", method="DUMMY", status="PAID")
        card = NfcCard.objects.create(uid="historical", serial_number="historical", user=self.buyer, status="INACTIVE")
        order.assigned_card = card
        order.save()
        stats = profile_fulfilments([profile])[profile.pk]
        self.assertEqual((stats["purchased"], stats["assigned"], stats["remaining"]), (1, 1, 0))
        self.assertEqual(self.detail(order)["assigned"], 1)
        self.assertEqual(self.detail(order)["remaining"], 0)

    def test_all_shared_urls_resolve_to_same_profile_and_reflect_profile_updates(self):
        order = self.order([("SHARED", 3, "CUSTOM")])
        self.assertEqual(self.post(order).status_code, 200)
        profile = order.recipients.first().profile
        for username in (profile.username, "updated-business"):
            profile.username = username
            profile.save(update_fields=["username"])
            for card in NfcCard.objects.all():
                self.assertEqual(card.programming_url, f"https://cards.example.com/nfc/{card.uid}")
                with patch("nfc_cards.views.log_event"), patch("customer_management.customer_analytics.services.record_event"):
                    response = self.client.get(reverse("nfc-cards-resolve", args=[card.uid]))
                self.assertEqual(response.status_code, 200, response.data)
                self.assertEqual(response.data["data"]["redirect_url"], profile.public_url_path)

    def test_unauthorized_requests_and_customer_card_scope(self):
        order = self.order([("INDIVIDUAL", 2, "CUSTOM")])
        self.assertEqual(self.post(order).status_code, 200)
        owner = order.recipients.first().user
        self.client.force_authenticate(owner)
        self.assertEqual(self.client.get(reverse("admin-card-assignment-orders")).status_code, 403)
        self.assertEqual(self.post(order).status_code, 403)
        card = NfcCard.objects.first()
        self.assertEqual(self.client.post(reverse("admin-card-programming", args=[card.pk]), {"confirmed": True}).status_code, 403)
        mine = self.client.get(reverse("nfc-my-card"))
        self.assertEqual(mine.status_code, 200, mine.data)
        self.assertEqual(len(mine.data["data"]), 1)
        self.client.force_authenticate(None)
        self.assertEqual(self.client.get(reverse("admin-card-assignment-orders")).status_code, 401)


@skipUnlessDBFeature("has_select_for_update")
class CardFulfilmentConcurrencyTests(TransactionTestCase):
    """Run on an isolated PostgreSQL test DB; SQLite cannot test row locks."""

    def setUp(self):
        self.buyer = make_user(email="concurrent-buyer@example.com")

    def race(self, jobs):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        from django.db import close_old_connections, connections
        from admin_api.cards.fulfilment import assign_batch

        barrier = Barrier(len(jobs))

        def worker(job):
            close_old_connections()
            try:
                barrier.wait(timeout=10)
                assign_batch(*job)
                return "assigned"
            except ValueError:
                return "rejected"
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=len(jobs)) as pool:
            futures = [pool.submit(worker, job) for job in jobs]
            return [future.result(timeout=20) for future in futures]

    def test_two_admins_cannot_consume_the_same_slot_with_different_cards(self):
        order = CardFulfilmentTests.order(self, [("SHARED", 1, "CUSTOM")])
        slot = order.recipients.first()
        jobs = [(order.pk, {"request_id": uuid.uuid4(), "cards": [{"recipient_id": slot.pk, "new_card": {}}]}) for _ in range(2)]
        self.assertCountEqual(self.race(jobs), ["assigned", "rejected"])
        self.assertEqual(NfcCard.objects.count(), 1)

    def test_two_orders_cannot_consume_the_same_inventory_card(self):
        orders = [CardFulfilmentTests.order(self, [("INDIVIDUAL", 1, "CUSTOM")]) for _ in range(2)]
        card = NfcCard.objects.create(uid="concurrent", serial_number="concurrent")
        jobs = [(order.pk, {"request_id": uuid.uuid4(), "cards": [{"recipient_id": order.recipients.first().pk, "card_id": card.pk}]}) for order in orders]
        self.assertCountEqual(self.race(jobs), ["assigned", "rejected"])
        self.assertEqual(OrderRecipient.objects.filter(assigned_card=card).count(), 1)

    def test_simultaneous_retries_register_the_same_generated_card_once(self):
        order = CardFulfilmentTests.order(self, [("SHARED", 1, "CUSTOM")])
        payload = {"request_id": uuid.uuid4(), "cards": [{"recipient_id": order.recipients.first().pk, "new_card": {}}]}
        self.assertEqual(self.race([(order.pk, payload), (order.pk, payload)]), ["assigned", "assigned"])
        self.assertEqual(NfcCard.objects.count(), 1)


class CardIdentifierMigrationTests(TransactionTestCase):
    def test_migration_stops_on_legacy_collisions_and_preserves_existing_records(self):
        from django.db import connection
        from django.db.migrations.executor import MigrationExecutor

        previous = [("nfc_cards", "0006_alter_nfccard_card_type")]
        latest = [("nfc_cards", "0007_card_programming_and_identifiers")]
        executor = MigrationExecutor(connection)
        all_latest = executor.loader.graph.leaf_nodes()
        executor.migrate(previous)
        Card = executor.loader.project_state(previous).apps.get_model("nfc_cards", "NfcCard")
        first = Card.objects.create(uid="MigrationUID", serial_number="MIGRATION-1")
        second = Card.objects.create(uid="migrationuid", serial_number="MIGRATION-2")
        try:
            with self.assertRaisesMessage(RuntimeError, "Case-insensitive duplicate NFC uid"):
                MigrationExecutor(connection).migrate(latest)
            self.assertEqual(Card.objects.count(), 2)
            self.assertEqual(Card.objects.get(pk=first.pk).uid, "MigrationUID")
        finally:
            # Rolling back this NFC migration also rolls back its dependents.
            Card.objects.filter(pk=second.pk).update(uid="DifferentMigrationUID")
            MigrationExecutor(connection).migrate(all_latest)
        self.assertEqual(NfcCard.objects.count(), 2)
        self.assertIsNone(NfcCard.objects.get(pk=first.pk).programmed_at)
