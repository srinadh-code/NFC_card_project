"""Replacement eligibility comes from the owner's paid physical assignment."""
from dataclasses import dataclass

from nfc_cards.fulfilment import fulfilment_orders, item_recipient_groups, paid_orders
from nfc_cards.models import NfcCard
from orders.models import Order, OrderItem, OrderRecipient
from profiles.models import Profile


@dataclass(frozen=True)
class ReplacementTarget:
    card: NfcCard
    item: OrderItem
    source: OrderRecipient | None
    profile: Profile | None

    @property
    def review(self):
        return self.card.card_type == NfcCard.CardType.REVIEW

    @property
    def configuration(self):
        return self.source.profile_configuration if self.source else self.item.profile_configuration

    def details(self):
        name = self.card.user.full_name
        if self.review:
            name = (self.source.review_business_name if self.source else self.profile.google_review_business_name) or name
        elif self.profile:
            name = self.profile.company or name
        return {
            "card_id": self.card.pk, "uid": self.card.uid, "status": self.card.status,
            "original_order_number": self.item.order.order_number,
            "display_name": name, "card_type": self.card.card_type,
            "configuration": self.configuration,
        }


def replacement_target(card, owner):
    if (card.user_id != owner.pk or not owner.is_active or owner.role != "CUSTOMER"
            or owner.recipient_activation_pending):
        raise ValueError("This card is not available for replacement.")
    review = card.card_type == NfcCard.CardType.REVIEW
    row = OrderRecipient.objects.filter(assigned_card=card).order_by("order", "pk").first()
    if row:
        order = fulfilment_orders(paid_orders().filter(pk=row.order_id)).first()
        if order and row.user_id == owner.pk:
            for item, slots, valid in item_recipient_groups(order):
                if not valid or item.card_type != card.card_type or row.pk not in {slot.pk for slot in slots}:
                    continue
                if review:
                    from nfc_cards.review_groups import card_review_group

                    group = card_review_group(card)
                    if group:
                        return ReplacementTarget(card, item, group["anchor"], group["anchor"].profile)
                    profile = getattr(owner, "profile", None)
                    if profile:
                        return ReplacementTarget(card, item, None, profile)
                else:
                    profile = getattr(owner, "profile", None)
                    if not profile or row.profile_id not in (None, profile.pk):
                        raise ValueError("This card's existing profile needs review.")
                    source = row
                    visited = set()
                    while source.repeat_source_id:
                        if source.pk in visited:
                            raise ValueError("This card's purchase history needs review.")
                        visited.add(source.pk)
                        source = source.repeat_source
                        if source.user_id != owner.pk or source.profile_id not in (None, profile.pk):
                            raise ValueError("This card's purchase history needs review.")
                    return ReplacementTarget(card, item, source, profile)
    else:
        order = fulfilment_orders(paid_orders().filter(assigned_card=card, customer=owner, recipients__isnull=True)).first()
        profile = getattr(owner, "profile", None)
        if order and profile:
            items = list(order.items.all())
            if len(items) == 1 and items[0].card_type == card.card_type:
                return ReplacementTarget(card, items[0], None, profile)
    raise ValueError("This card has no verified purchase and profile or Review destination.")


def select_replacement(card_id, user, *, lock=False):
    cards = NfcCard.objects.filter(pk=card_id, user=user, status=NfcCard.Status.LOST)
    if lock:
        cards = cards.select_for_update()
    card = cards.first()
    if card is None:
        raise ValueError("Choose a lost card assigned to your account.")
    if Order.objects.filter(replacement_for=card).exists():
        raise ValueError("A replacement has already been ordered for this card.")
    return replacement_target(card, user)


def replacement_order_details(order):
    if not order.replacement_for_id:
        return None
    card = order.replacement_for
    try:
        return replacement_target(card, order.customer).details()
    except ValueError:
        return {"card_id": card.pk, "uid": card.uid, "status": card.status, "card_type": card.card_type}


def replacement_started(card):
    return (Order.objects.filter(replacement_for=card).exists()
            or card.replacement_checkouts.filter(status="CREATED").exists())
