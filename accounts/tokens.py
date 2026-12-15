"""JWT issuance shared by login and refresh without changing response shapes."""

from datetime import timedelta

from rest_framework_simplejwt.tokens import RefreshToken

from .security import access_token_minutes


class ConfiguredRefreshToken(RefreshToken):
    @property
    def access_token(self):
        access = super().access_token
        minutes = access_token_minutes()
        if minutes:
            access.set_exp(from_time=self.current_time, lifetime=timedelta(minutes=minutes))
        return access


def valid_purchaser_checkout(user, token):
    """Only a server-issued, paid checkout session can authorize a pending buyer.

    This does not complete password setup or confer recipient entitlement.
    Normal JWTs for pending recipients continue to fail authentication.
    """
    from django.core.exceptions import ValidationError
    from payments.models import CheckoutSession
    checkout_id = token.get("purchaser_checkout")
    if not checkout_id or user.role != "CUSTOMER":
        return False
    try:
        return CheckoutSession.objects.filter(
            public_id=checkout_id, status="FULFILLED", email_verified=True,
            order__customer=user, paid_at__isnull=False, email__iexact=user.email,
        ).exists()
    except (ValueError, ValidationError):
        return False
