import uuid

from django.conf import settings
from django.db import models, router, transaction

# The 5-step fulfilment pipeline every non-cancelled order moves through.
# Modeled as explicit nullable timestamps (rather than a JSON blob) so each
# transition date is a real, queryable column — matches how `activated_on`/
# `assigned_on` are modeled on NfcCard.
TRACKING_STEPS = [
    ("placed_at", "Order Placed"),
    ("confirmed_at", "Order Confirmed"),
    ("shipped_at", "Shipped"),
    ("out_for_delivery_at", "Out for Delivery"),
    ("delivered_at", "Delivered"),
]

class OrderNumberSequence(models.Model):
    """Persistent annual high-water mark; independent of order deletion."""
    year = models.PositiveIntegerField(primary_key=True)
    value = models.PositiveIntegerField(default=0)


def lock_sqlite_order_writes(using="default"):
    """Acquire SQLite's writer lock before reading checkout state.

    PostgreSQL uses the existing select_for_update locks instead. A no-op
    UPDATE locks even an empty sequence table without consuming an ID.
    Call only at the start of an atomic checkout transaction.
    """
    from django.db import connections
    connection = connections[using]
    if connection.vendor == "sqlite":
        with connection.cursor() as cursor:
            cursor.execute("UPDATE orders_ordernumbersequence SET value = value WHERE year = 0")


def generate_order_number(using="default"):
    from django.utils import timezone
    from django.db import connections
    year = timezone.now().astimezone(timezone.get_default_timezone()).year
    # An atomic upsert takes the database write lock on SQLite and the row
    # lock on PostgreSQL, including when this year's row does not yet exist.
    with connections[using].cursor() as cursor:
        cursor.execute(
            'INSERT INTO orders_ordernumbersequence (year, value) VALUES (%s, 1) '
            'ON CONFLICT (year) DO UPDATE SET value = orders_ordernumbersequence.value + 1 '
            'RETURNING value', [year],
        )
        value = cursor.fetchone()[0]
    if value > 999999:
        raise ValueError("Annual order number capacity exceeded.")
    return f"VRG-{year}-{value:06d}"


class Order(models.Model):
    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending"
        PROCESSING = "PROCESSING", "Processing"
        SHIPPED = "SHIPPED", "Shipped"
        OUT_FOR_DELIVERY = "OUT_FOR_DELIVERY", "Out for Delivery"
        DELIVERED = "DELIVERED", "Delivered"
        COMPLETED = "COMPLETED", "Completed"
        CANCELLED = "CANCELLED", "Cancelled"

    class PaymentMethod(models.TextChoices):
        UPI = "UPI", "UPI"
        CARD = "CARD", "Card"
        NET_BANKING = "NET_BANKING", "Net Banking"
        RAZORPAY = "RAZORPAY", "Razorpay"
        COD = "COD", "COD"
        # Temporary test payment (payments/services.py) — local development
        # or an explicitly enabled test environment only, never live.
        DUMMY = "DUMMY", "Dummy / Test Payment"

    class PaymentStatus(models.TextChoices):
        PAID = "PAID", "Paid"
        REFUNDED = "REFUNDED", "Refunded"
        FAILED = "FAILED", "Failed"
        PENDING = "PENDING", "Pending"

    customer = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="orders"
    )
    # Immutable checkout contacts; blank for historical orders.
    purchaser_name = models.CharField(max_length=150, blank=True, default="")
    purchaser_email = models.EmailField(blank=True, default="")
    purchaser_phone = models.CharField(max_length=20, blank=True, default="")
    delivery_phone = models.CharField(max_length=20, blank=True, default="")
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.PENDING)

    # Public-facing order code (see generate_order_number above) — the
    # identifier a customer types into the public /track-order page.
    # Nullable at the DB level only so existing rows can be backfilled by
    # migration; every order (new or backfilled) always ends up with one
    # via save() below.
    order_number = models.CharField(max_length=20, unique=True, null=True, blank=True, db_index=True)

    # Opaque, unguessable credential for the *anonymous* Track Order page —
    # the human-readable "ORD000013" shown to customers is just this row's
    # sequential pk zero-padded, so it alone must never grant access (an
    # attacker could just increment it). PublicOrderTrackingView requires
    # this token to match the order looked up by pk; an authenticated
    # customer viewing their own order (CustomerOrderDetailView) needs no
    # token, since ownership is already proven by the session.
    tracking_token = models.UUIDField(default=uuid.uuid4, unique=True, editable=False, db_index=True)

    # One-per-submission-attempt token the client generates and resends on
    # every retry/double-click of the *same* checkout attempt (see
    # CustomerOrderCreateSerializer/CustomerOrderListCreateView). Unique
    # per-customer (see Meta.constraints below) — not globally unique, since
    # two different customers' independently-generated keys coinciding is a
    # coincidence, not a duplicate. Nullable (not blank=True + default="")
    # so admin-created orders, which never send one, all store NULL rather
    # than colliding with each other on "".
    idempotency_key = models.CharField(max_length=64, null=True, blank=True, db_index=True)

    # `amount` is the truly final line-items total — after BOTH the
    # per-item promotional discount (baked into each OrderItem.price
    # already) and this order-level first-order discount below. The two
    # fields here are that second layer's own snapshot, frozen at order
    # creation time exactly like every other pricing snapshot on this
    # model/OrderItem: editing the global FIRST_ORDER_DISCOUNT_PERCENTAGE
    # later, or the customer placing a second order, must never change
    # what this specific order shows it charged. Null (not just 0) when
    # the discount didn't apply, so "was this a first-order discount" is
    # never ambiguous with "it applied for ₹0".
    first_order_discount_percentage = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)
    first_order_discount_amount = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    shipping = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    payment_method = models.CharField(max_length=12, choices=PaymentMethod.choices)
    payment_status = models.CharField(max_length=10, choices=PaymentStatus.choices, default=PaymentStatus.PENDING)

    # Shipping address snapshot — kept on the order itself (not a live FK to a
    # profile/address record) so it stays accurate even if the customer later
    # edits their profile.
    shipping_line1 = models.CharField(max_length=255)
    shipping_city = models.CharField(max_length=100)
    shipping_state = models.CharField(max_length=100)
    shipping_pincode = models.CharField(max_length=12)
    shipping_country = models.CharField(max_length=100, default="India")

    # Fulfilment: the physical card admin ties to this order so it shows up
    # on the customer's My Card page. One card fulfils at most one order.
    assigned_card = models.OneToOneField(
        "nfc_cards.NfcCard",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="fulfils_order",
    )
    replacement_for = models.OneToOneField(
        "nfc_cards.NfcCard", on_delete=models.PROTECT, null=True, blank=True,
        related_name="replacement_order",
    )

    placed_at = models.DateTimeField(auto_now_add=True)
    confirmed_at = models.DateTimeField(null=True, blank=True)
    shipped_at = models.DateTimeField(null=True, blank=True)
    out_for_delivery_at = models.DateTimeField(null=True, blank=True)
    delivered_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-placed_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["customer", "idempotency_key"],
                name="unique_customer_idempotency_key",
            ),
        ]

    def __str__(self):
        return f"Order #{self.id} ({self.customer.email})"

    def save(self, *args, **kwargs):
        using = kwargs.get("using") or router.db_for_write(type(self), instance=self)
        with transaction.atomic(using=using):
            if not self._state.adding:
                original = type(self).objects.using(using).get(pk=self.pk).order_number
                if original != self.order_number:
                    raise ValueError("Order numbers cannot be changed after creation.")
            elif not self.order_number:
                self.order_number = generate_order_number(using)
            super().save(*args, **kwargs)

    @property
    def total(self):
        return self.amount + self.shipping


class OrderItem(models.Model):
    """Line item snapshot — no live FK to a Product model (the catalog is
    still a static frontend list, not a backend domain), so name/type/color/
    price are captured as they were at order time."""

    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="items")
    product_id = models.CharField(max_length=40)
    name = models.CharField(max_length=150)
    card_type = models.CharField(max_length=10)
    color = models.CharField(max_length=30)
    repeat_source = models.ForeignKey("orders.OrderRecipient", on_delete=models.PROTECT, null=True, blank=True, related_name="+")
    profile_configuration = models.CharField(max_length=16, choices=[("INDIVIDUAL", "Individual Profiles"), ("SHARED", "Shared Business Profile")], default="INDIVIDUAL")
    qty = models.PositiveIntegerField(default=1)
    # Bulk pricing tier that set the per-unit price ("Buy 3"), snapshotted
    # like everything else here. Blank when the single-card price applied.
    pricing_tier = models.CharField(max_length=50, blank=True, default="")
    # The per-unit price actually paid — already discounted, if any offer
    # applied. Unchanged in meaning from before this field existed.
    price = models.DecimalField(max_digits=10, decimal_places=2)

    # Pricing snapshot — computed once by common.discounts at order
    # creation time and frozen here, same reasoning as every other
    # snapshot field on this model: an offer edited or expired later must
    # never change what a past order shows it charged. original_price is
    # null (not just equal to price) for a line with no offer at all, so
    # "was this ever discounted" never depends on comparing two decimals.
    original_price = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    discount_type = models.CharField(max_length=10, blank=True, default="")
    discount_value = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    discount_amount = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    promo_code_used = models.CharField(max_length=50, blank=True, default="")
    # SET_NULL, never CASCADE: deleting the Announcement later must not
    # delete history of what a past order actually paid (original_price/
    # discount_amount/price above already have the real numbers regardless
    # of whether this link survives).
    applied_offer = models.ForeignKey(
        "customer_notifications.Announcement", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )

    def __str__(self):
        return f"{self.name} x{self.qty} (order #{self.order_id})"


class Transaction(models.Model):
    """Payment ledger entry for an order. No real payment gateway is wired
    up yet — rows are created/updated by admins for manual reconciliation
    (COD, bank transfer, gateway webhook to be added later)."""

    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="transactions")
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    method = models.CharField(max_length=12, choices=Order.PaymentMethod.choices)
    status = models.CharField(max_length=10, choices=Order.PaymentStatus.choices)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"Transaction #{self.id} for order #{self.order_id}"


class OrderRecipient(models.Model):
    """One physical-card fulfilment slot on a purchaser's order.

    Shared group slots reuse one recipient account, profile and email claim.
    Each slot retains its own inventory assignment and activation status.
    """

    class InvitationStatus(models.TextChoices):
        PENDING = "PENDING", "Pending"
        SENT = "SENT", "Sent"
        ACCEPTED = "ACCEPTED", "Accepted"
        EXPIRED = "EXPIRED", "Expired"
        FAILED = "FAILED", "Failed"

    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="recipients")
    # A recipient owns this purchased product, independently of the buyer.
    # Blank is reserved for historical allocations that cannot be inferred.
    card_type = models.CharField(max_length=10, blank=True, default="")
    name = models.CharField(max_length=150)
    email = models.EmailField(db_index=True)
    phone = models.CharField(max_length=20, null=True, blank=True, default="")
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="order_recipients",
    )
    profile = models.ForeignKey(
        "profiles.Profile",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="order_recipients",
    )
    assigned_card = models.ForeignKey(
        "nfc_cards.NfcCard",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="recipient_assignments",
    )
    email_allocation = models.ForeignKey(
        "RecipientEmailAllocation",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="recipients",
    )
    repeat_source = models.ForeignKey("orders.OrderRecipient", on_delete=models.PROTECT, null=True, blank=True, related_name="+")
    profile_configuration = models.CharField(max_length=16, choices=[("INDIVIDUAL", "Individual Profiles"), ("SHARED", "Shared Business Profile")], default="INDIVIDUAL")
    shared_group = models.CharField(max_length=16, blank=True, default="")
    # Authoritative on the first slot of a shared Review group; individual slots own their settings.
    review_business_name = models.CharField(max_length=150, blank=True, default="")
    review_url = models.URLField(max_length=2048, blank=True, default="")
    invitation_status = models.CharField(max_length=12, choices=InvitationStatus.choices, default=InvitationStatus.PENDING)
    invitation_sent_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["order", "pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["assigned_card"],
                condition=models.Q(assigned_card__isnull=False),
                name="unique_recipient_physical_card",
            ),
        ]

    def __str__(self):
        return f"{self.name} <{self.email}> ({self.order_id})"


class RepeatPurchaseConsent(models.Model):
    """Recipient permission to buy more cards, scoped to one historical order."""
    source_order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="repeat_consents")
    profile = models.ForeignKey("profiles.Profile", on_delete=models.CASCADE, related_name="repeat_consents")
    granted_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["source_order", "profile"], name="unique_order_profile_repeat_consent")]


class RecipientEmailAllocation(models.Model):
    """Unique email claim and its current buyer, not proof of a card assignment.

    Empty claims can be reused in place; recipient orders and live payment
    reservations determine whether the claim is still occupied.
    """

    normalized_email = models.EmailField(max_length=254)
    # CUSTOM scopes all digital cards (including WOODEN); REVIEW is separate.
    # Historical ambiguous claims remain blank and conservatively protect both.
    card_type = models.CharField(max_length=10, blank=True, default="CUSTOM")
    owner_email = models.EmailField(max_length=254)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["normalized_email", "card_type"],
                name="unique_recipient_email_card_type",
            ),
        ]

    def __str__(self):
        return self.normalized_email


class RecipientEmailReservation(models.Model):
    """A pending payment attempt using an existing buyer-owned allocation."""

    allocation = models.ForeignKey(
        RecipientEmailAllocation,
        on_delete=models.CASCADE,
        related_name="reservations",
    )
    checkout_session_id = models.UUIDField(db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["allocation", "checkout_session_id"],
                name="unique_recipient_email_checkout_reservation",
            ),
        ]
