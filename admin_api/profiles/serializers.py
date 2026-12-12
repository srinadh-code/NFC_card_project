# Admin-facing digital-profile management. Distinct from admin_api.customers
# (which lists CUSTOMER Users) — this module treats profiles.Profile itself
# as the resource, matching the frontend's separate "Profiles" admin page
# (its own id space, profile link, activate/suspend action).
from rest_framework import serializers

from accounts.models import User
from profiles.models import Profile
from profiles.serializers import SocialLinkSerializer


class AdminProfileSerializer(serializers.ModelSerializer):
    full_name = serializers.CharField(source="user.full_name", read_only=True)
    email = serializers.EmailField(source="user.email", read_only=True)
    phone = serializers.CharField(source="user.phone", read_only=True)
    avatar = serializers.SerializerMethodField()
    profile_link = serializers.SerializerMethodField()
    social_links = SocialLinkSerializer(many=True, read_only=True)
    fulfilment = serializers.SerializerMethodField()

    class Meta:
        model = Profile
        fields = [
            "id",
            "full_name",
            "username",
            "designation",
            "company",
            "email",
            "phone",
            "bio",
            "avatar",
            "profile_link",
            "google_review_url",
            "status",
            "social_links",
            "created_at",
            "fulfilment",
        ]
        read_only_fields = fields

    def get_avatar(self, obj):
        if obj.avatar:
            return obj.avatar.url
        return obj.user.avatar_url

    def get_profile_link(self, obj):
        return obj.public_url_path

    def get_fulfilment(self, obj):
        from nfc_cards.fulfilment import profile_fulfilments
        cached = self.context.get("fulfilments")
        return cached[obj.pk] if cached is not None else profile_fulfilments([obj])[obj.pk]


class AdminProfileUpdateSerializer(serializers.Serializer):
    """Admin editing someone else's profile — same writable fields as the
    customer's own ProfileSerializer, just not scoped to request.user."""

    full_name = serializers.CharField(source="user.full_name", max_length=150, required=False)
    email = serializers.EmailField(source="user.email", required=False)
    designation = serializers.CharField(max_length=150, required=False, allow_blank=True)
    company = serializers.CharField(max_length=150, required=False, allow_blank=True)
    phone = serializers.CharField(source="user.phone", max_length=20, required=False, allow_blank=True)
    bio = serializers.CharField(required=False, allow_blank=True)
    # Lets admin configure a customer's Google Review Card destination on
    # their behalf — there's no customer-facing settings field for this yet
    # (see the QR Code page's Google Review Card section, which currently
    # reports it as "not set up"), so this is the one place it can actually
    # be set today.
    google_review_url = serializers.URLField(required=False, allow_blank=True)

    def validate_email(self, value):
        qs = User.objects.filter(email__iexact=value)
        profile = self.context.get("profile")
        if profile is not None:
            qs = qs.exclude(pk=profile.user_id)
        if qs.exists():
            raise serializers.ValidationError("This email is already in use by another account.")
        return value

    def save(self, profile):
        data = self.validated_data
        user_data = data.pop("user", {})
        changed = []
        if "full_name" in user_data:
            profile.user.full_name = user_data["full_name"]
            changed.append("full_name")
        if "email" in user_data:
            profile.user.email = user_data["email"]
            changed.append("email")
        if "phone" in user_data:
            profile.user.phone = user_data["phone"]
            changed.append("phone")
        if changed:
            profile.user.save(update_fields=changed)

        profile_fields = []
        for field in ("designation", "company", "bio", "google_review_url"):
            if field in data:
                setattr(profile, field, data[field])
                profile_fields.append(field)
        if profile_fields:
            profile.save(update_fields=[*profile_fields, "updated_at"])

        return profile
