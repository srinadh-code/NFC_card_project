from django.contrib import admin
from django.core.exceptions import ValidationError
from django.forms import modelform_factory
from django.test import SimpleTestCase, TestCase
from django.db import IntegrityError, transaction
from django.urls import reverse
from rest_framework.test import APITestCase

from website_content.models import GeneralSettings
from website_content.support_contact import normalize_contact_number, PUBLIC_MESSAGE


class SupportNumberTests(SimpleTestCase):
    def test_normalizes_international_formatting(self):
        for number in ("+44 (20) 7946-0958", "0044 20 7946 0958"):
            self.assertEqual(normalize_contact_number(number), "+442079460958")

    def test_rejects_incomplete_or_unsafe_numbers(self):
        for number in ("+123", "02079460958", "+1234567890123456", "javascript:alert(1)", "+44 20 x123", "++442079460958", "٤٤٢٠٧٩٤٦٠٩٥٨"):
            with self.subTest(number=number), self.assertRaises(ValidationError):
                normalize_contact_number(number)
        self.assertEqual(normalize_contact_number(""), "")

class SupportConfigurationTests(TestCase):
    def test_native_admin_validates_and_normalizes_independent_numbers(self):
        form_class = modelform_factory(GeneralSettings, fields=("whatsapp_enabled", "whatsapp_number", "calling_enabled", "calling_number"))
        valid = form_class(instance=GeneralSettings.objects.first(), data={"whatsapp_enabled": True, "whatsapp_number": "+44 (20) 7946-0958", "calling_enabled": True, "calling_number": "+1 (202) 555-0147"})
        self.assertTrue(valid.is_valid(), valid.errors)
        self.assertEqual(valid.instance.whatsapp_number, "+442079460958")
        self.assertEqual(valid.instance.calling_number, "+12025550147")
        invalid = form_class(instance=GeneralSettings.objects.first(), data={"whatsapp_enabled": True, "whatsapp_number": ""})
        self.assertFalse(invalid.is_valid())
        self.assertIn("whatsapp_number", invalid.errors)
        self.assertIn(GeneralSettings, admin.site._registry)

    def test_duplicate_configuration_is_rejected_by_database(self):
        original = GeneralSettings.objects.first()
        with self.assertRaises(IntegrityError), transaction.atomic():
            GeneralSettings.objects.create(site_name="Duplicate settings")
        self.assertEqual(GeneralSettings.objects.count(), 1)
        self.assertEqual(GeneralSettings.objects.get_or_create()[0].pk, original.pk)


class SupportContactPublicTests(APITestCase):
    def test_public_defaults_are_disabled_and_explicitly_allowlisted(self):
        response = self.client.get(reverse("public-settings"))
        self.assertEqual(response.status_code, 200)
        data = response.data["data"]
        self.assertEqual(data["whatsapp_enabled"], bool(data["site_phone"]))
        self.assertEqual(data["calling_enabled"], bool(data["site_phone"]))
        self.assertEqual(data["whatsapp_number"], normalize_contact_number(data["site_phone"]))
        self.assertEqual(data["whatsapp_public_message"], PUBLIC_MESSAGE)
        for secret in ("company_logo_public_id", "favicon_public_id", "id", "created_at", "smtp_password", "razorpay_secret"):
            self.assertNotIn(secret, data)

    def test_configuration_returns_distinct_numbers_and_messages(self):
        obj = GeneralSettings.objects.first()
        obj.site_phone = "+44 (20) 7946-0958"
        obj.whatsapp_enabled = obj.calling_enabled = True
        obj.whatsapp_number = "+44 (20) 7946-0958"
        obj.calling_number = "+1 (202) 555-0147"
        obj.whatsapp_customer_message = "Custom support & help"
        obj.full_clean()
        obj.save()
        data = self.client.get(reverse("public-settings")).data["data"]
        self.assertTrue(data["whatsapp_enabled"])
        self.assertEqual(data["whatsapp_number"], "+442079460958")
        self.assertEqual(data["calling_number"], "+442079460958")
        self.assertEqual(data["whatsapp_customer_message"], "Custom support & help")

    def test_invalid_imported_settings_fail_closed(self):
        GeneralSettings.objects.update(site_phone="invalid", whatsapp_enabled=True, whatsapp_number="invalid", calling_enabled=True, calling_number="")
        data = self.client.get(reverse("public-settings")).data["data"]
        self.assertFalse(data["whatsapp_enabled"])
        self.assertFalse(data["calling_enabled"])
        self.assertEqual(data["whatsapp_number"], "")

    def test_read_only_endpoint(self):
        self.assertEqual(self.client.patch(reverse("public-settings"), {"whatsapp_enabled": True}, format="json").status_code, 405)


class SitePhoneIntegrationTests(APITestCase):
    def test_admin_updates_clear_and_validation(self):
        from common.test_utils import make_user
        self.client.force_authenticate(user=make_user(email="phone-admin@example.com", role="ADMIN"))
        for value, expected in [("98765-43210", "+919876543210"), ("+1 (202) 555-0147", "+12025550147"), ("", "")]:
            response = self.client.patch(reverse("admin-settings"), {"site_phone": value}, format="json")
            self.assertEqual(response.status_code, 200, response.data)
            self.assertEqual(response.data["data"]["site_phone"], expected)
            public = self.client.get(reverse("public-settings"))
            self.assertIn("no-store", public["Cache-Control"])
            for prefix in ("whatsapp", "calling"):
                self.assertEqual(public.data["data"][prefix + "_number"], expected)
                self.assertEqual(public.data["data"][prefix + "_enabled"], bool(expected))
        for invalid in ("invalid", "1234567890", "+91 1234567890", "442079460958"):
            response = self.client.patch(reverse("admin-settings"), {"site_phone": invalid}, format="json")
            self.assertEqual(response.status_code, 400)
        self.assertEqual(GeneralSettings.objects.first().site_phone, "")

    def test_non_admin_cannot_change_phone(self):
        from common.test_utils import make_user
        url = reverse("admin-settings")
        self.assertEqual(self.client.patch(url, {"site_phone": "9876543210"}, format="json").status_code, 401)
        self.client.force_authenticate(user=make_user(email="phone-customer@example.com"))
        self.assertEqual(self.client.patch(url, {"site_phone": "9876543210"}, format="json").status_code, 403)
