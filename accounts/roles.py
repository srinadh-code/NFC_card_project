"""Roles derived from orders and cards, gated by initial recipient setup.

A purchaser login does not complete recipient activation. Existing customer
entitlements are retained; newly pending purchaser/recipients must complete
recipient setup before RECIPIENT is returned to clients or permissions.
"""

from django.db.models import Exists, OuterRef, Q

from .models import User

PURCHASER = "PURCHASER"
RECIPIENT = "RECIPIENT"


def customized_profile_condition():
    """Q on a Profile queryset: the profile has customer-entered content."""
    from profiles.models import CustomField, CustomLink, SocialLink

    return (
        Q(company__gt="") | Q(designation__gt="") | Q(bio__gt="") | Q(website__gt="")
        | Q(address__gt="") | Q(google_review_url__gt="")
        | Q(avatar__gt="") | Q(cover_image__gt="")
        | Q(Exists(SocialLink.objects.filter(profile_id=OuterRef("pk"), enabled=True).exclude(url="")))
        | Q(Exists(CustomLink.objects.filter(profile_id=OuterRef("pk"), enabled=True).exclude(url="")))
        | Q(Exists(CustomField.objects.filter(profile_id=OuterRef("pk")).exclude(value="")))
    )


def recipient_condition(user_field="pk"):
    """Q matching RECIPIENT accounts. ``user_field`` names the user id in the
    queryset being filtered: "pk" for User, "user_id" for Profile."""
    from nfc_cards.models import NfcCard
    from orders.models import Order, OrderRecipient
    from profiles.models import Profile

    user_ref = OuterRef(user_field)
    paid = Order.PaymentStatus.PAID
    allocated = Exists(OrderRecipient.objects.filter(user_id=user_ref, order__payment_status=paid))
    has_card = Exists(NfcCard.objects.filter(user_id=user_ref))
    legacy_order = Exists(Order.objects.filter(customer_id=user_ref, payment_status=paid, recipients__isnull=True))
    bought_for_others = Exists(Order.objects.filter(customer_id=user_ref, payment_status=paid, recipients__isnull=False))
    customized = Exists(Profile.objects.filter(user_id=user_ref).filter(customized_profile_condition()))
    role = Q(role=User.Role.CUSTOMER) if user_field == "pk" else Q(user__role=User.Role.CUSTOMER)
    activated = Q(recipient_setup_required=False) if user_field == "pk" else Q(user__recipient_setup_required=False)
    return role & activated & Q(
        ~Q(bought_for_others) | Q(allocated) | Q(has_card) | Q(legacy_order) | Q(customized)
    )


def recipient_users():
    return User.objects.filter(recipient_condition())


def is_recipient(user):
    if not getattr(user, "is_authenticated", False) or user.role != User.Role.CUSTOMER:
        return False
    if user.must_change_password and user.orders.exists():
        return False
    # Not cached on the user object: the same object can outlive the moment
    # a recipient allocation is linked, and this is a single EXISTS query.
    return recipient_users().filter(pk=user.pk).exists()


def is_purchaser(user):
    if not getattr(user, "is_authenticated", False) or user.role != User.Role.CUSTOMER:
        return False
    return user.orders.exists()


def roles_for(user):
    roles = []
    if is_purchaser(user):
        roles.append(PURCHASER)
    if is_recipient(user):
        roles.append(RECIPIENT)
    return roles
