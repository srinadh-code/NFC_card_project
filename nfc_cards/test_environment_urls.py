"""Trusted frontend origins for local and deployed profile/NFC links."""
import os
import runpy
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import unquote, urlsplit

from django.conf import settings
from django.test import SimpleTestCase, override_settings, RequestFactory
from django.urls import reverse
from rest_framework.test import APITestCase

from admin_api import test_card_fulfilment as fixtures
from admin_api.customers.serializers import AdminCustomerListSerializer
from customer_management.customer_profiles.serializers import CustomerProfileSerializer
from customer_management.customer_qr_codes.services import _target_url
from nfc_cards.fulfilment import profile_url
from nfc_cards.models import NfcCard, _programming_origin, review_uid_from_identifier
from profiles.models import Profile
from profiles.serializers import ProfileSerializer


@override_settings(PUBLIC_NFC_BASE_URL="")
class EnvironmentUrlTests(SimpleTestCase):
    def test_profile_qr_and_card_urls_share_the_configured_environment_origin(self):
        profile = Profile(username="srinadh")
        for environment, origin in (("development", "http://localhost:5174"), ("production", "https://nfc-card-project-peach.vercel.app")):
            with self.subTest(environment=environment), override_settings(DJANGO_ENV=environment, FRONTEND_URL=origin + "/"):
                self.assertEqual(profile.public_url, f"{origin}/u/srinadh")
                self.assertEqual(profile_url(profile), profile.public_url)
                self.assertEqual(_target_url(profile), f"{origin}/u/srinadh?src=qr")
                card = NfcCard(uid="123", user_id=1, status="ASSIGNED")
                self.assertEqual(card.programming_url, f"{origin}/nfc/123")
                card.card_type = "REVIEW"
                identifier = unquote(urlsplit(card.programming_url).path.removeprefix("/nfc/"))
                self.assertEqual(review_uid_from_identifier(identifier), "123")

    @override_settings(DJANGO_ENV="development", FRONTEND_URL="http://localhost:5174")
    def test_profile_serializers_ignore_request_host_and_forwarded_host(self):
        profile = Profile(username="srinadh")
        request = RequestFactory().get("/", HTTP_HOST="untrusted.invalid", HTTP_X_FORWARDED_HOST="production-api.example.com")
        for serializer in (ProfileSerializer, CustomerProfileSerializer):
            self.assertEqual(serializer(context={"request": request}).get_profile_url(profile), "http://localhost:5174/u/srinadh")
        customer = SimpleNamespace(digital_profile=profile)
        field = AdminCustomerListSerializer(context={"request": request}).fields["profile_url"]
        self.assertEqual(field.get_attribute(customer), "http://localhost:5174/u/srinadh")

    @override_settings(DJANGO_ENV="production", FRONTEND_URL="https://frontend.example.com", PUBLIC_NFC_BASE_URL="https://cards.example.com/")
    def test_explicit_trusted_override_is_consistent(self):
        profile = Profile(username="owner")
        self.assertEqual(profile.public_url, "https://cards.example.com/u/owner")
        self.assertEqual(_target_url(profile), "https://cards.example.com/u/owner?src=qr")

    def test_development_origin_validation_still_rejects_unsafe_configuration(self):
        for origin in ("http://localhost.evil.example:5174", "http://owner@localhost:5174", "http://localhost:5174/api", "http://localhost:5174?next=evil", "http://localhost:0", "http://localhost:99999", "http://192.168.0.1:5174"):
            with self.subTest(origin=origin), override_settings(DJANGO_ENV="development", FRONTEND_URL=origin):
                self.assertIsNone(_programming_origin())

    def test_default_public_origin_has_no_production_fallback_in_either_environment(self):
        for environment, frontend in (("development", "http://localhost:5174"), ("production", "https://frontend.example.com")):
            values = {"DJANGO_ENV": environment, "FRONTEND_URL": frontend, "DEBUG": "False", "SECRET_KEY": "url-settings-tests-only-" + "x" * 50,
                      "DATABASE_URL": "postgresql://test:test@localhost/unused"}
            with self.subTest(environment=environment), patch.dict(os.environ, values, clear=True), patch("dotenv.load_dotenv", return_value=False):
                result = runpy.run_path(str(settings.BASE_DIR / "config" / "settings.py"))
                self.assertEqual(result["FRONTEND_URL"], frontend)
                self.assertEqual(result["PUBLIC_NFC_BASE_URL"], "")


@override_settings(PUBLIC_NFC_BASE_URL="")
class EnvironmentResolverTests(APITestCase):
    setUp = fixtures.CardFulfilmentTests.setUp
    order = fixtures.CardFulfilmentTests.order
    post = fixtures.CardFulfilmentTests.post
    detail = fixtures.CardFulfilmentTests.detail

    def test_all_three_shared_links_resolve_to_same_profile_in_both_environments(self):
        order = self.order([("SHARED", 3, "CUSTOM")])
        self.assertEqual(self.post(order).status_code, 200)
        profile = order.recipients.first().profile
        for environment, origin in (("development", "http://localhost:5174"), ("production", "https://nfc-card-project-peach.vercel.app")):
            with self.subTest(environment=environment), override_settings(DJANGO_ENV=environment, FRONTEND_URL=origin):
                cards = [slot["card"] for slot in self.detail(order)["groups"][0]["slots"]]
                self.assertEqual(len({card["programming_url"] for card in cards}), 3)
                self.assertEqual({card["profile_url"] for card in cards}, {origin + profile.public_url_path})
                for card in cards:
                    self.assertEqual(card["programming_url"], f'{origin}/nfc/{card["uid"]}')
                    with patch("nfc_cards.views.log_event"), patch("customer_management.customer_analytics.services.record_event"):
                        response = self.client.get(reverse("nfc-cards-resolve", args=[card["uid"]]))
                    self.assertEqual(response.status_code, 200)
                    self.assertEqual(response.data["data"]["redirect_url"], profile.public_url_path)

    def test_individual_profiles_stay_separate_and_review_identifier_is_environment_independent(self):
        order = self.order([("INDIVIDUAL", 2, "CUSTOM")])
        self.assertEqual(self.post(order).status_code, 200)
        tokens = set()
        for environment, origin in (("development", "http://localhost:5174"), ("production", "https://nfc-card-project-peach.vercel.app")):
            with override_settings(DJANGO_ENV=environment, FRONTEND_URL=origin):
                cards = [slot["card"] for slot in self.detail(order)["groups"][0]["slots"]]
                self.assertEqual(len({card["profile_url"] for card in cards}), 2)
                for card in cards:
                    self.assertTrue(card["profile_url"].startswith(origin + "/u/"))
                review = NfcCard(uid="EXISTING-REVIEW", card_type="REVIEW", user_id=1, status="ACTIVE")
                tokens.add(unquote(urlsplit(review.programming_url).path.removeprefix("/nfc/")))
        self.assertEqual(len(tokens), 1)
        self.assertEqual(review_uid_from_identifier(tokens.pop()), "EXISTING-REVIEW")
