"""Checkout capabilities and safe, bounded cleanup; no customer records deleted."""
from datetime import timedelta
from django.conf import settings
from django.core import signing
from django.utils import timezone

SALT = "payments.checkout-reservation.v1"


def reservation_lifetime():
    return max(60, int(getattr(settings, "CHECKOUT_RESERVATION_SECONDS", 1800)))


def checkout_token(session):
    return signing.dumps({"id": str(session.public_id)}, salt=SALT)


def owned_checkout(checkout_id, token):
    from .models import CheckoutSession
    from .services import CheckoutError
    try:
        proof = signing.loads(token or "", salt=SALT, max_age=86400)
        if proof.get("id") != str(checkout_id):
            raise ValueError
        session = CheckoutSession.objects.filter(public_id=checkout_id).first()
        if session is None:
            raise ValueError
        return session
    except (signing.BadSignature, ValueError, TypeError, AttributeError):
        raise CheckoutError("This checkout reservation could not be verified.", status=403)


def expire_test_reservations(email=None):
    # Real gateway orders can still settle. They require reconciliation, never
    # time-only release. Test sessions cannot settle without our row-locked confirm.
    from .models import CheckoutSession
    from orders.models import RecipientEmailReservation
    from .services import cancel_checkout_session
    sessions = CheckoutSession.objects.filter(
        provider=CheckoutSession.Provider.DUMMY, status=CheckoutSession.Status.CREATED,
        created_at__lte=timezone.now() - timedelta(seconds=reservation_lifetime()),
    )
    if email:
        sessions = sessions.filter(public_id__in=RecipientEmailReservation.objects.filter(
            allocation__normalized_email=email).values("checkout_session_id"))
    count = 0
    for session_id in sessions.values_list("public_id", flat=True).iterator():
        result = cancel_checkout_session(session_id)
        count += bool(result["released"])
    return count
