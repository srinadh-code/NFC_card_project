from django.db.models import Exists, OuterRef, Prefetch, prefetch_related_objects

from accounts.models import User
from accounts.roles import customized_profile_condition
from admin_api.cards.inventory import with_card_configuration
from nfc_cards.fulfilment import paid_orders
from nfc_cards.models import NfcCard
from nfc_cards.review import digital_profiles
from orders.models import Order, OrderRecipient
from profiles.models import Profile


def paid_recipient_allocations():
    return OrderRecipient.objects.filter(order_id__in=paid_orders().values("pk"))


def customer_accounts():
    """Admin visibility follows card ownership and paid allocations independently of login setup."""
    user = OuterRef("pk")
    orders = Order.objects.filter(customer_id=user)
    slots = OrderRecipient.objects.filter(user_id=user)
    profiles = Profile.objects.filter(user_id=user)
    # Historical self purchases can predate both recipient slots and the ledger.
    legacy_orders = orders.filter(payment_status=Order.PaymentStatus.PAID, recipients__isnull=True).exclude(
        status=Order.Status.CANCELLED,
    )
    return User.objects.filter(role=User.Role.CUSTOMER, is_staff=False).filter(
        Exists(paid_recipient_allocations().filter(user_id=user))
        | Exists(NfcCard.objects.filter(user_id=user))
        | Exists(profiles.filter(customized_profile_condition()))
        | (Exists(profiles) & Exists(legacy_orders))
        | (Exists(profiles) & ~Exists(orders) & ~Exists(slots))  # Existing standalone profiles.
    )


def customer_directory(*, detail=False):
    profiles = digital_profiles(Profile.objects.all())
    allocations = paid_recipient_allocations()
    if detail:
        profiles = profiles.prefetch_related("social_links")
        allocations = allocations.select_related("order", "assigned_card", "profile", "user__onboarding", "repeat_source__order")
    return customer_accounts().prefetch_related(
        Prefetch("profile", queryset=profiles, to_attr="digital_profile"),
        Prefetch("order_recipients", queryset=allocations, to_attr="paid_allocations"),
        "orders",
    )


def prefetch_customer_cards(customers):
    if not customers:
        return

    cards = NfcCard.objects.filter(user_id__in=[customer.pk for customer in customers])
    cards = with_card_configuration(cards).annotate(has_recipient_assignment=Exists(
        OrderRecipient.objects.filter(assigned_card_id=OuterRef("pk")),
    ))
    prefetch_related_objects(customers, Prefetch("nfc_cards", queryset=cards))

