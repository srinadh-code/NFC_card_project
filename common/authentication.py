from rest_framework.exceptions import AuthenticationFailed
from rest_framework_simplejwt.authentication import JWTAuthentication


class ActivatedJWTAuthentication(JWTAuthentication):
    """Reject pending login identities unless the JWT proves a paid checkout.

    Verified buyers may use purchaser features before choosing a password.
    Recipient APIs still enforce the separate recipient activation boundary.
    Ordinary tokens for accounts awaiting setup remain invalid.
    """

    def get_user(self, validated_token):
        user = super().get_user(validated_token)
        from accounts.tokens import valid_purchaser_checkout
        if getattr(user, "must_change_password", False) and not valid_purchaser_checkout(user, validated_token):
            raise AuthenticationFailed("Please finish setting up your account password first.", code="password_change_required")
        return user
