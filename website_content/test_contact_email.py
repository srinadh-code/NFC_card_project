"""Contact consolidation and legacy API compatibility; no external delivery."""
from importlib import import_module
from types import SimpleNamespace
from unittest.mock import patch

from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TestCase, override_settings
from django.urls import reverse
from rest_framework.test import APITestCase

from common.test_utils import make_user
from website_content.models import GeneralSettings


class ContactEmailMigrationTests(TestCase):
    def test_preserves_support_or_copies_only_valid_legacy_contact(self):
        migration = import_module("website_content.migrations.0024_consolidate_contact_email")
        historical_apps = MigrationExecutor(connection).loader.project_state(
            [("website_content", "0023_general_settings_singleton")]
        ).apps
        row = GeneralSettings.objects.get()
        cases = [
            ("help@example.com", "old@example.com", "help@example.com"),
            ("help@example.com", "", "help@example.com"),
            ("", "old@example.com", "old@example.com"),
            ("", "", ""),
            ("", "invalid", ""),
            ("invalid", "old@example.com", "old@example.com"),
        ]
        for support, legacy, expected in cases:
            with self.subTest(support=support, legacy=legacy):
                GeneralSettings.objects.filter(pk=row.pk).update(support_email=support, site_email=legacy)
                for _ in range(2):  # Re-running is safe and preserves the legacy data.
                    migration.consolidate_contact_email(historical_apps, SimpleNamespace(connection=connection))
                    row.refresh_from_db()
                    self.assertEqual(row.support_email, expected)
                    self.assertEqual(row.site_email, legacy)
                    self.assertEqual(GeneralSettings.objects.count(), 1)


class ContactEmailAPITests(APITestCase):
    def setUp(self):
        self.client.force_authenticate(make_user(email="contact-admin@example.com", role="ADMIN"))
        self.row = GeneralSettings.objects.get()

    def test_updates_and_clears_single_contact_and_legacy_read_alias(self):
        GeneralSettings.objects.filter(pk=self.row.pk).update(site_email="frozen@example.com")
        for email in ("first@example.com", "second@example.com", ""):
            response = self.client.patch(reverse("admin-settings"), {
                "support_email": email, "site_email": "stale-client@example.com",
            }, format="json")
            self.assertEqual(response.status_code, 200, response.data)
            for data in (response.data["data"], self.client.get(reverse("public-settings")).data["data"]):
                self.assertEqual(data["support_email"], email)
                self.assertEqual(data["site_email"], email)
            self.row.refresh_from_db()
            self.assertEqual(self.row.support_email, email)
            self.assertEqual(self.row.site_email, "frozen@example.com")
        public = self.client.get(reverse("public-settings"))
        self.assertIn("no-store", public["Cache-Control"])

    def test_legacy_only_patch_cannot_change_contact(self):
        GeneralSettings.objects.filter(pk=self.row.pk).update(support_email="help@example.com")
        response = self.client.patch(reverse("admin-settings"), {"site_email": "old@example.com"}, format="json")
        self.assertEqual(response.status_code, 200)
        self.row.refresh_from_db()
        self.assertEqual(self.row.support_email, "help@example.com")

    def test_invalid_contact_is_rejected_without_changing_saved_value(self):
        GeneralSettings.objects.filter(pk=self.row.pk).update(support_email="help@example.com")
        for value in ("invalid", "a@b@c.com", "a@example.com\nBcc: other@example.com"):
            response = self.client.patch(reverse("admin-settings"), {"support_email": value}, format="json")
            self.assertEqual(response.status_code, 400, response.data)
            self.assertIn("support_email", response.data["errors"])
        self.row.refresh_from_db()
        self.assertEqual(self.row.support_email, "help@example.com")

    @override_settings(DEFAULT_FROM_EMAIL="sender@example.com")
    def test_contact_update_does_not_change_sender_or_send_email(self):
        from accounts.emails import _email_connection_and_sender
        before = _email_connection_and_sender()
        with patch("accounts.onboarding.send_email") as delivery, patch("requests.post") as provider:
            response = self.client.patch(reverse("admin-settings"), {"support_email": "help@example.com"}, format="json")
        self.assertEqual(response.status_code, 200)
        delivery.assert_not_called()
        provider.assert_not_called()
        self.assertEqual(_email_connection_and_sender(), before)

    def test_native_admin_cannot_edit_legacy_column(self):
        from django.contrib import admin
        fields = admin.site._registry[GeneralSettings].get_form(None).base_fields
        self.assertNotIn("site_email", fields)
        self.assertIn("support_email", fields)
