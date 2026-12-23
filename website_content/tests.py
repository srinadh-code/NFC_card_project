from unittest.mock import patch

from django.urls import reverse
from rest_framework import status
from rest_framework.test import APITestCase

from common.test_utils import make_user

from .models import (
    FeaturesPageCard,
    FeaturesPageSettings,
    GeneralSettings,
    HomeHero,
    OrderCardPageSettings,
    OrderCardProduct,
    Statistic,
)


class GeneralSettingsPublicViewTests(APITestCase):
    """The public read endpoint that drives the public website's header/
    footer/contact info — must work with no auth and never expose the
    admin-only write endpoint."""

    def test_returns_seeded_defaults_with_no_auth(self):
        response = self.client.get(reverse("public-settings"))

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        data = response.data["data"]
        self.assertEqual(data["site_name"], "VR's NEXORA")
        self.assertEqual(data["site_email"], "support@vrsnexora.com")
        self.assertEqual(set(data.keys()), {
            "site_name", "site_email", "site_phone", "site_address", "currency", "timezone",
            "office_name", "office_address_line1", "office_address_line2", "office_landmark",
            "office_locality", "office_city", "office_district", "office_state", "office_pincode",
            "office_country", "office_phone", "support_email", "support_phone", "website_url",
            "company_logo_url", "favicon_url",
            "whatsapp_enabled", "whatsapp_number", "calling_enabled", "calling_number",
            "whatsapp_public_message", "whatsapp_customer_message", "whatsapp_purchaser_message",
        })

    def test_reflects_admin_updates(self):
        obj = GeneralSettings.objects.first()
        obj.site_name = "ABC Digital"
        obj.support_email = "hello@abcdigital.com"
        obj.save()

        response = self.client.get(reverse("public-settings"))

        self.assertEqual(response.data["data"]["site_name"], "ABC Digital")
        self.assertEqual(response.data["data"]["site_email"], "hello@abcdigital.com")


class GeneralSettingsAdminViewTests(APITestCase):
    def setUp(self):
        super().setUp()
        self.admin = make_user(email="admin@example.com", role="ADMIN")
        self.customer = make_user(email="customer2@example.com")

    def test_requires_authentication(self):
        response = self.client.get(reverse("admin-settings"))
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_requires_admin_role(self):
        self.client.force_authenticate(user=self.customer)
        response = self.client.get(reverse("admin-settings"))
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_admin_can_update_settings(self):
        self.client.force_authenticate(user=self.admin)
        payload = {
            "site_name": "ABC Digital",
            "support_email": "hello@abcdigital.com",
            "site_phone": "+91 98765 43210",
            "site_address": "Bengaluru, Karnataka, India",
            "currency": "USD",
            "timezone": "UTC",
        }

        response = self.client.put(reverse("admin-settings"), payload, format="json")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        data = response.data["data"]
        self.assertEqual(data["site_name"], "ABC Digital")
        self.assertEqual(data["currency"], "USD")

        # Persisted — a second request (simulating a page refresh) sees the same values.
        refreshed = self.client.get(reverse("admin-settings"))
        self.assertEqual(refreshed.data["data"]["site_email"], "hello@abcdigital.com")

    def test_invalid_email_is_rejected(self):
        self.client.force_authenticate(user=self.admin)
        response = self.client.patch(reverse("admin-settings"), {"support_email": "not-an-email"}, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)


class FeaturesPagePublicViewTests(APITestCase):
    """The composed public payload the Features page fetches in one call —
    migration 0010 seeds a real page/cards/analytics/cta/statistics row set,
    so these run against that same seeded content rather than fixtures."""

    def test_returns_seeded_content_with_no_auth(self):
        response = self.client.get(reverse("public-features-page"))

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        data = response.data["data"]
        self.assertIsNotNone(data["page"])
        self.assertEqual(data["page"]["hero_heading_line1"], "More Than a Card.")
        self.assertGreaterEqual(len(data["cards"]), 6)
        self.assertIsNotNone(data["analytics"])
        self.assertIsNotNone(data["cta"])
        # Statistics are scoped to this page only — never Home's/About's rows.
        self.assertTrue(all(s["page"] == "features" for s in data["statistics"]))

    def test_hides_inactive_card(self):
        card = FeaturesPageCard.objects.create(
            title="Draft Card", description="Not ready yet", icon="Zap", is_active=False
        )
        response = self.client.get(reverse("public-features-page"))
        ids = [c["id"] for c in response.data["data"]["cards"]]
        self.assertNotIn(card.id, ids)

    def test_404_when_page_settings_missing(self):
        FeaturesPageSettings.objects.all().delete()
        response = self.client.get(reverse("public-features-page"))
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)


class FeaturesPageCardAdminViewTests(APITestCase):
    """Full CRUD + reorder + the Cloudinary-cleanup-on-delete contract for
    the Features page's own card collection."""

    def setUp(self):
        super().setUp()
        self.admin = make_user(email="features-admin@example.com", role="ADMIN")
        self.customer = make_user(email="features-customer@example.com")

    def test_requires_admin_role(self):
        self.client.force_authenticate(user=self.customer)
        response = self.client.get(reverse("admin-features-cards"))
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_admin_can_create_update_and_delete_a_card(self):
        self.client.force_authenticate(user=self.admin)

        create = self.client.post(
            reverse("admin-features-cards"),
            {"title": "Bulk Discounts", "description": "Save on multi-card orders.", "icon": "Tag"},
            format="json",
        )
        self.assertEqual(create.status_code, status.HTTP_201_CREATED)
        card_id = create.data["data"]["id"]

        update = self.client.patch(
            reverse("admin-features-card-detail", args=[card_id]),
            {"title": "Bulk Pricing"},
            format="json",
        )
        self.assertEqual(update.status_code, status.HTTP_200_OK)
        self.assertEqual(update.data["data"]["title"], "Bulk Pricing")

        delete = self.client.delete(reverse("admin-features-card-detail", args=[card_id]))
        self.assertEqual(delete.status_code, status.HTTP_200_OK)
        self.assertFalse(FeaturesPageCard.objects.filter(pk=card_id).exists())

    def test_deleting_a_card_cleans_up_its_cloudinary_asset(self):
        self.client.force_authenticate(user=self.admin)
        card = FeaturesPageCard.objects.create(
            title="With Image",
            description="...",
            icon="Zap",
            image_url="https://res.cloudinary.com/demo/image/upload/v1/website/features/abc123.png",
            image_public_id="website/features/abc123",
        )

        with patch("website_content.views.base.delete_image") as mock_delete:
            response = self.client.delete(reverse("admin-features-card-detail", args=[card.id]))

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        mock_delete.assert_called_once_with("website/features/abc123")

    def test_deleting_a_card_with_no_image_does_not_call_cloudinary(self):
        self.client.force_authenticate(user=self.admin)
        card = FeaturesPageCard.objects.create(title="No Image", description="...", icon="Zap")

        with patch("website_content.views.base.delete_image") as mock_delete:
            self.client.delete(reverse("admin-features-card-detail", args=[card.id]))

        mock_delete.assert_not_called()

    def test_reorder(self):
        self.client.force_authenticate(user=self.admin)
        a = FeaturesPageCard.objects.create(title="A", description="", icon="Zap", display_order=0)
        b = FeaturesPageCard.objects.create(title="B", description="", icon="Zap", display_order=1)

        response = self.client.patch(
            reverse("admin-features-cards-reorder"), {"order": [b.id, a.id]}, format="json"
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        a.refresh_from_db()
        b.refresh_from_db()
        self.assertEqual(b.display_order, 0)
        self.assertEqual(a.display_order, 1)


class FeaturesPageSettingsAdminViewTests(APITestCase):
    def setUp(self):
        super().setUp()
        self.admin = make_user(email="features-settings-admin@example.com", role="ADMIN")

    def test_admin_can_update_hero_copy(self):
        self.client.force_authenticate(user=self.admin)
        response = self.client.patch(
            reverse("admin-features-page"),
            {"hero_heading_line1": "Updated Heading", "trusted_users_count": "25,000+"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["data"]["hero_heading_line1"], "Updated Heading")

        # Reflected immediately on the public composed payload — no cache to bust.
        public = self.client.get(reverse("public-features-page"))
        self.assertEqual(public.data["data"]["page"]["trusted_users_count"], "25,000+")


class FeaturesStatisticsTests(APITestCase):
    """Statistics reuse the shared Statistic model with page="features" —
    confirms that filter actually isolates this page's rows from Home/About."""

    def test_admin_list_filters_to_features_page(self):
        admin = make_user(email="stats-admin@example.com", role="ADMIN")
        self.client.force_authenticate(user=admin)
        Statistic.objects.create(page="home", value="1", label="Home Stat")

        response = self.client.get(reverse("admin-statistics"), {"page": "features"})

        labels = [s["label"] for s in response.data["data"]]
        self.assertNotIn("Home Stat", labels)
        self.assertTrue(all(s["page"] == "features" for s in response.data["data"]))


class OrderCardPublicViewTests(APITestCase):
    """The composed public payload the /shop page fetches in one call —
    migration 0012 seeds a real page/products/trust-badges row set."""

    def test_returns_seeded_content_with_no_auth(self):
        response = self.client.get(reverse("public-order-card"))

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        data = response.data["data"]
        self.assertEqual(data["page"]["page_title"], "Choose Your VR's Gateway Card")
        slugs = {p["slug"] for p in data["products"]}
        self.assertEqual(slugs, {"custom", "google-review"})
        self.assertEqual(len(data["trust_badges"]), 4)

    def test_hides_inactive_product(self):
        product = OrderCardProduct.objects.create(
            slug="draft-product",
            name="Draft",
            price="1.00",
            card_type="CUSTOM",
            is_active=False,
        )
        response = self.client.get(reverse("public-order-card"))
        slugs = [p["slug"] for p in response.data["data"]["products"]]
        self.assertNotIn(product.slug, slugs)

    def test_404_when_page_settings_missing(self):
        OrderCardPageSettings.objects.all().delete()
        response = self.client.get(reverse("public-order-card"))
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)


class OrderCardProductAdminViewTests(APITestCase):
    """Full CRUD + reorder + slug-uniqueness + Cloudinary-cleanup-on-delete
    for the Order Card product catalog."""

    def setUp(self):
        super().setUp()
        self.admin = make_user(email="order-card-admin@example.com", role="ADMIN")
        self.customer = make_user(email="order-card-customer@example.com")

    def test_requires_admin_role(self):
        self.client.force_authenticate(user=self.customer)
        response = self.client.get(reverse("admin-order-card-products"))
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_admin_can_create_update_and_delete_a_product(self):
        self.client.force_authenticate(user=self.admin)

        create = self.client.post(
            reverse("admin-order-card-products"),
            {"slug": "wooden", "name": "NEXORA Wooden", "price": "799.00", "card_type": "WOODEN"},
            format="json",
        )
        self.assertEqual(create.status_code, status.HTTP_201_CREATED)
        product_id = create.data["data"]["id"]

        update = self.client.patch(
            reverse("admin-order-card-product-detail", args=[product_id]),
            {"price": "849.00"},
            format="json",
        )
        self.assertEqual(update.status_code, status.HTTP_200_OK)
        self.assertEqual(update.data["data"]["price"], "849.00")

        delete = self.client.delete(reverse("admin-order-card-product-detail", args=[product_id]))
        self.assertEqual(delete.status_code, status.HTTP_200_OK)
        self.assertFalse(OrderCardProduct.objects.filter(pk=product_id).exists())

    def test_duplicate_slug_is_rejected(self):
        self.client.force_authenticate(user=self.admin)
        response = self.client.post(
            reverse("admin-order-card-products"),
            {"slug": "custom", "name": "Another Custom", "price": "1.00", "card_type": "CUSTOM"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_deleting_a_product_cleans_up_its_cloudinary_asset(self):
        self.client.force_authenticate(user=self.admin)
        product = OrderCardProduct.objects.create(
            slug="with-image",
            name="With Image",
            price="1.00",
            card_type="CUSTOM",
            image_url="https://res.cloudinary.com/demo/image/upload/v1/website/order-card/abc123.png",
            image_public_id="website/order-card/abc123",
        )

        with patch("website_content.views.admin.delete_image") as mock_delete:
            response = self.client.delete(reverse("admin-order-card-product-detail", args=[product.id]))

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        mock_delete.assert_called_once_with("website/order-card/abc123")

    def test_reorder(self):
        self.client.force_authenticate(user=self.admin)
        a = OrderCardProduct.objects.create(
            slug="prod-a", name="A", price="1.00", card_type="CUSTOM", display_order=0
        )
        b = OrderCardProduct.objects.create(
            slug="prod-b", name="B", price="1.00", card_type="CUSTOM", display_order=1
        )

        response = self.client.patch(
            reverse("admin-order-card-products-reorder"), {"order": [b.id, a.id]}, format="json"
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        a.refresh_from_db()
        b.refresh_from_db()
        self.assertEqual(b.display_order, 0)
        self.assertEqual(a.display_order, 1)


class OrderCardPageSettingsAdminViewTests(APITestCase):
    def setUp(self):
        super().setUp()
        self.admin = make_user(email="order-card-settings-admin@example.com", role="ADMIN")

    def test_admin_can_update_and_it_reflects_publicly(self):
        self.client.force_authenticate(user=self.admin)
        response = self.client.patch(
            reverse("admin-order-card-page"),
            {"page_title": "Updated Title"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)

        public = self.client.get(reverse("public-order-card"))
        self.assertEqual(public.data["data"]["page"]["page_title"], "Updated Title")


MP4_HEADER = b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom"


def _mp4(name="demo.mp4", content=MP4_HEADER + b"\x00" * 64, content_type="video/mp4"):
    from django.core.files.uploadedfile import SimpleUploadedFile

    return SimpleUploadedFile(name, content, content_type=content_type)


def _cloudinary_result(public_id):
    return {
        "public_id": public_id,
        "secure_url": f"https://res.cloudinary.com/demo/video/upload/{public_id}.mp4",
        "resource_type": "video",
        "format": "mp4",
    }


@patch("common.video_storage._cloudinary_configured", return_value=True)
class HomeHeroDemoVideoAdminViewTests(APITestCase):
    """Upload/replace of the Home "Watch Demo" video — Cloudinary is mocked,
    so these never touch a real Cloudinary account."""

    def setUp(self):
        self.admin = make_user(email="video-admin@example.com", role="ADMIN")
        self.customer = make_user(email="video-customer@example.com")
        self.url = reverse("admin-home-hero-demo-video")

    def test_requires_admin_role(self, _configured):
        self.client.force_authenticate(user=self.customer)
        with patch("common.video_storage.cloudinary.uploader.upload_large") as mock_upload:
            response = self.client.post(self.url, {"video": _mp4()}, format="multipart")
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        mock_upload.assert_not_called()

    def test_upload_saves_url_and_public_endpoint_returns_it(self, _configured):
        self.client.force_authenticate(user=self.admin)
        with patch(
            "common.video_storage.cloudinary.uploader.upload_large",
            return_value=_cloudinary_result("website/home/videos/v1"),
        ) as mock_upload:
            response = self.client.post(self.url, {"video": _mp4()}, format="multipart")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(mock_upload.call_args.kwargs["resource_type"], "video")
        hero = HomeHero.objects.get()
        self.assertEqual(hero.demo_video_public_id, "website/home/videos/v1")
        self.assertEqual(hero.demo_video_filename, "demo.mp4")
        self.assertIsNotNone(hero.demo_video_uploaded_at)

        public = self.client.get(reverse("public-home"))
        self.assertEqual(public.data["data"]["hero"]["demo_video_url"], hero.demo_video_url)

    def test_replace_deletes_old_video_only_after_saving_the_new_one(self, _configured):
        HomeHero.objects.create(demo_video_url="https://example.com/old.mp4", demo_video_public_id="old")
        self.client.force_authenticate(user=self.admin)
        with patch(
            "common.video_storage.cloudinary.uploader.upload_large",
            return_value=_cloudinary_result("website/home/videos/v2"),
        ), patch("common.video_storage.cloudinary.uploader.destroy") as mock_destroy:
            with self.captureOnCommitCallbacks(execute=True):
                response = self.client.post(self.url, {"video": _mp4("new.mp4")}, format="multipart")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(HomeHero.objects.count(), 1)
        self.assertEqual(HomeHero.objects.get().demo_video_public_id, "website/home/videos/v2")
        mock_destroy.assert_called_once_with("old", resource_type="video", invalidate=True)

    def test_failed_upload_keeps_the_existing_video(self, _configured):
        HomeHero.objects.create(demo_video_url="https://example.com/old.mp4", demo_video_public_id="old")
        self.client.force_authenticate(user=self.admin)
        with patch(
            "common.video_storage.cloudinary.uploader.upload_large", side_effect=Exception("network down")
        ), patch("common.video_storage.cloudinary.uploader.destroy") as mock_destroy:
            response = self.client.post(self.url, {"video": _mp4()}, format="multipart")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("Video upload failed", str(response.data))
        self.assertEqual(HomeHero.objects.get().demo_video_public_id, "old")
        mock_destroy.assert_not_called()

    def test_rejects_invalid_files_before_uploading(self, _configured):
        self.client.force_authenticate(user=self.admin)
        cases = [
            _mp4("clip.mov", content_type="video/quicktime"),
            _mp4("fake.mp4", content=b"definitely not a video file"),
            _mp4("empty.mp4", content=b""),
        ]
        with patch("common.video_storage.cloudinary.uploader.upload_large") as mock_upload:
            for file_obj in cases:
                response = self.client.post(self.url, {"video": file_obj}, format="multipart")
                self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST, file_obj.name)
            missing = self.client.post(self.url, {}, format="multipart")
        self.assertEqual(missing.status_code, status.HTTP_400_BAD_REQUEST)
        mock_upload.assert_not_called()

    def test_rejects_files_over_the_size_limit(self, _configured):
        self.client.force_authenticate(user=self.admin)
        with patch("common.video_storage.MAX_UPLOAD_BYTES", 32), patch(
            "common.video_storage.cloudinary.uploader.upload_large"
        ) as mock_upload:
            response = self.client.post(self.url, {"video": _mp4()}, format="multipart")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        mock_upload.assert_not_called()

    def test_non_mp4_result_from_cloudinary_is_discarded(self, _configured):
        self.client.force_authenticate(user=self.admin)
        bad = {**_cloudinary_result("website/home/videos/odd"), "format": "webm"}
        with patch("common.video_storage.cloudinary.uploader.upload_large", return_value=bad), patch(
            "common.video_storage.cloudinary.uploader.destroy"
        ) as mock_destroy:
            response = self.client.post(self.url, {"video": _mp4()}, format="multipart")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        mock_destroy.assert_called_once_with("website/home/videos/odd", resource_type="video", invalidate=True)
        self.assertFalse(HomeHero.objects.filter(demo_video_public_id="website/home/videos/odd").exists())
