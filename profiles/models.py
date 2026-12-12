from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import URLValidator
from django.db import IntegrityError, models, transaction
from django.utils.text import slugify

from common.templates import DEFAULT_TEMPLATE, TEMPLATE_CHOICES

GOOGLE_MAPS_URL_MARKERS = ("google.com/maps", "maps.google.", "goo.gl/maps", "maps.app.goo.gl")


def validate_google_maps_url(value):
    """Must be a well-formed URL that's recognizably a Google Maps link —
    loose on purpose (Google Maps links come from many regional domains and
    shortened goo.gl forms), just enough to catch an unrelated URL."""
    if not value:
        return
    URLValidator()(value)
    if not any(marker in value.lower() for marker in GOOGLE_MAPS_URL_MARKERS):
        raise ValidationError("Enter a valid Google Maps link.")


SOCIAL_PLATFORMS = [
    "LinkedIn",
    "Instagram",
    "Facebook",
    "WhatsApp",
    "YouTube",
    "Twitter",
    "GitHub",
    "Telegram",
    "Website",
]


class Profile(models.Model):
    class Status(models.TextChoices):
        ACTIVE = "ACTIVE", "Active"
        SUSPENDED = "SUSPENDED", "Suspended"

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="profile"
    )
    username = models.SlugField(max_length=60, unique=True, db_index=True)
    designation = models.CharField(max_length=150, blank=True)
    company = models.CharField(max_length=150, blank=True)
    alternate_phone = models.CharField(max_length=20, blank=True)
    website = models.URLField(blank=True)
    address = models.CharField(max_length=255, blank=True)
    city = models.CharField(max_length=100, blank=True)
    state = models.CharField(max_length=100, blank=True)
    country = models.CharField(max_length=100, blank=True)
    google_maps_url = models.URLField(blank=True, validators=[validate_google_maps_url])
    # Where this customer's Google Review Card should send customers to
    # leave a review (e.g. a "g.page/r/.../review" or Maps "write a review"
    # link). Independent of `google_maps_url` above (that's a location/
    # directions link) and of `selected_template` (the Google Review Card
    # is a separate product from the NEXORA digital-profile card and never
    # participates in profile-template selection). Blank until set — no
    # review destination is invented when this is empty.
    google_review_url = models.URLField(max_length=2048, blank=True)
    google_review_business_name = models.CharField(max_length=150, blank=True, default="")
    bio = models.TextField(blank=True)
    avatar = models.ImageField(upload_to="profile_avatars/", null=True, blank=True)
    cover_image = models.ImageField(upload_to="profile_covers/", null=True, blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.ACTIVE)

    # The one profile-card visual template this customer has chosen, from
    # among the templates their purchased plan entitles them to (see
    # common.templates / orders.services.get_allowed_templates). Selected in
    # the QR Code page and used by both the QR-page preview and the public
    # profile — a single field so there's exactly one source of truth.
    selected_template = models.CharField(max_length=30, choices=TEMPLATE_CHOICES, default=DEFAULT_TEMPLATE)

    class LuxuryTheme(models.TextChoices):
        GREEN = "green", "Luxury Green"
        BLUE = "blue", "Luxury Blue"
        BLACK = "black", "Luxury Black"

    # Color variant used only when selected_template == "luxury" — a single
    # reusable Template 1 component switches its palette based on this
    # instead of the app defining 3 separate templates. Defaults to BLACK so
    # customers who already picked Luxury keep their current look.
    luxury_theme = models.CharField(max_length=10, choices=LuxuryTheme.choices, default=LuxuryTheme.BLACK)

    class FutureTheme(models.TextChoices):
        GREEN = "green", "Future Green"
        BLUE = "blue", "Future Blue"
        BLACK = "black", "Future Black"

    # Color variant used only when selected_template == "future" — same
    # single-reusable-component-with-a-palette-switch approach as
    # luxury_theme above. Defaults to GREEN, the template's current/original
    # look, so existing customers on "future" keep the same appearance.
    future_theme = models.CharField(max_length=10, choices=FutureTheme.choices, default=FutureTheme.GREEN)

    class ImpactTheme(models.TextChoices):
        RED = "red", "Impact Red"
        BLUE = "blue", "Impact Blue"
        BLACK = "black", "Impact Black"
        WHITE = "white", "Impact White"

    # Color variant used only when selected_template == "impact" — same
    # approach as luxury_theme/future_theme above. Defaults to RED, this
    # template's primary/original look.
    impact_theme = models.CharField(max_length=10, choices=ImpactTheme.choices, default=ImpactTheme.RED)

    class GlassTheme(models.TextChoices):
        WHITE = "white", "Glass White"
        BLUE = "blue", "Glass Blue"
        GREEN = "green", "Glass Green"

    # Color variant used only when selected_template == "glass" — same
    # approach as luxury_theme/future_theme/impact_theme above. Defaults to
    # BLUE, this template's original look.
    glass_theme = models.CharField(max_length=10, choices=GlassTheme.choices, default=GlassTheme.BLUE)

    # Per-profile privacy settings (replaces the frontend's single global
    # client-side store — each customer's visibility is now their own).
    profile_public = models.BooleanField(default=True)
    show_in_search = models.BooleanField(default=True)

    # Field-level contact visibility — replaces the old single
    # show_contact_info toggle (too broad: a customer couldn't show their
    # city while hiding their phone number). Each one independently gates
    # exactly one field on PublicProfileSerializer; see get_email/get_phone/
    # get_address/get_city/get_state there. All default True so an existing
    # customer's public profile looks the same immediately after this
    # migration as it did under the old all-or-nothing flag.
    show_address = models.BooleanField(default=True)
    show_city = models.BooleanField(default=True)
    show_state = models.BooleanField(default=True)
    show_phone = models.BooleanField(default=True)
    show_email = models.BooleanField(default=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return self.username

    @property
    def public_url_path(self):
        return f"/u/{self.username}"

    @property
    def public_url(self):
        # Use the same trusted frontend origin as physical NFC links.
        from nfc_cards.models import _programming_origin
        origin = _programming_origin()
        return f"{origin}{self.public_url_path}" if origin else None

    @staticmethod
    def _unique_username(base):
        base = slugify(base) or "user"
        base = base[:50]
        candidate = base
        suffix = 1
        while Profile.objects.filter(username=candidate).exists():
            suffix += 1
            candidate = f"{base}{suffix}"
        return candidate

    @classmethod
    def ensure_for_user(cls, user):
        """
        Idempotent get-or-create, mirroring the frontend's previous
        ensureCustomerProfile() pattern: safe to call on every
        verify-email/login without creating duplicates.
        """
        profile = getattr(user, "profile", None)
        if profile is not None:
            return profile

        # A brand-new account's dashboard fires several requests at once,
        # each of which can get here — the first to insert wins and the
        # rest use its profile instead of failing on the unique user/
        # username constraint. (A username clash with a *different* user
        # just retries with the next free name.)
        for _ in range(3):
            username = cls._unique_username(user.full_name or user.email.split("@")[0])
            try:
                with transaction.atomic():
                    profile = cls.objects.create(user=user, username=username)
                    SocialLink.objects.bulk_create(
                        [
                            SocialLink(profile=profile, platform=platform, url="", enabled=False, display_order=i)
                            for i, platform in enumerate(SOCIAL_PLATFORMS)
                        ]
                    )
                return profile
            except IntegrityError:
                existing = cls.objects.filter(user=user).first()
                if existing is not None:
                    return existing
        raise IntegrityError(f"Could not create a profile for user {user.pk}.")


class SocialLink(models.Model):
    PLATFORM_CHOICES = [(p, p) for p in SOCIAL_PLATFORMS]

    profile = models.ForeignKey(Profile, on_delete=models.CASCADE, related_name="social_links")
    platform = models.CharField(max_length=20, choices=PLATFORM_CHOICES)
    url = models.URLField(blank=True)
    enabled = models.BooleanField(default=False)
    display_order = models.PositiveIntegerField(default=0)

    class Meta:
        unique_together = ("profile", "platform")
        ordering = ["display_order", "id"]

    def __str__(self):
        return f"{self.profile.username} / {self.platform}"


class CustomLink(models.Model):
    profile = models.ForeignKey(Profile, on_delete=models.CASCADE, related_name="custom_links")
    label = models.CharField(max_length=100)
    url = models.URLField()
    enabled = models.BooleanField(default=True)
    display_order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["display_order", "id"]

    def __str__(self):
        return f"{self.profile.username} / {self.label}"


class CustomField(models.Model):
    profile = models.ForeignKey(Profile, on_delete=models.CASCADE, related_name="custom_fields")
    label = models.CharField(max_length=100)
    value = models.CharField(max_length=255)
    display_order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["display_order", "id"]

    def __str__(self):
        return f"{self.profile.username} / {self.label}"
