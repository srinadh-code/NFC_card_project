"""Customer accounts for orders placed through the guest checkout.

Order of events:

1. Payment succeeds (payments.services.fulfill) -> provision_customer().
   * New email: a CUSTOMER account is created *pending activation* — no
     usable password and `must_change_password` set. Only recipients get a
     profile. Purchasers who only buy for others get a setup link after commit.
   * Existing email: the order is attached to that account; nothing about
     the account changes.
2. An admin moves the order to Processing (admin_api.orders) ->
   start_activation_for_order(). Only for a recipient account still pending
   activation, and only the first time: a single-use, expiring set-password
   link is issued (only its hash is stored, accounts.models.EmailOTP) and
   emailed with the username. Saving Processing again sends nothing.
3. The purchaser or recipient opens their purpose-specific link, sets a password
   (accounts.views.AccountActivationCompleteView) and can then log in.

Never emails a password. A failed or lost email is recovered with
reissue_and_send() (admin "Resend activation email"), which issues a new
link and retires the old one. Every attempt and error is recorded on
CustomerOnboarding; email failures never touch the order.
"""

import logging
import threading
import time

from django.conf import settings
from django.db import IntegrityError, connection, transaction
from django.db.models import Q
from django.template.loader import render_to_string
from django.utils import timezone

from common.card_products import DIGITAL_CARD_NAME, DIGITAL_CARD_TYPE

from .emails import PERMANENT_RECIPIENT_FAILURE_CODES, PermanentEmailDeliveryError
from .models import CustomerOnboarding, EmailOTP, User

logger = logging.getLogger("accounts.onboarding")

# Delays before each retry of a failed activation-email send.
EMAIL_RETRY_DELAYS_SECONDS = (2, 10)

ACTIVATION_SUBJECT = "Your VR's Gateway Customer Account Is Ready!"
CARD_READY_SUBJECT = "Your VR's Gateway Card Is Ready"
CARD_ASSIGNMENT_SUBJECT = "Your VR's Gateway NFC Card is Ready for Activation!"


def normalize_email(email):
    return (email or "").strip().lower()


def email_delivery_details(status, *, queued=False, error=""):
    """Describe stored transport evidence without inventing mailbox delivery."""
    if status == "PENDING" and error == "dispatch_outcome_unknown":
        state = "UNVERIFIED"
    elif status == "FAILED":
        state = "BOUNCED" if error == "recipient_bounced" else "FAILED"
    elif status == "SENT":
        state = "ACCEPTED"
    else:
        state = "QUEUED" if queued else "NOT_QUEUED"
    labels = {
        "NOT_QUEUED": "Not queued",
        "QUEUED": "Queued",
        "ACCEPTED": "Accepted by email service; delivery unverified",
        "FAILED": "Failed",
        "BOUNCED": "Bounced",
        "UNVERIFIED": "Outcome unverified; check provider records before retrying",
    }
    return {"email_delivery_status": state, "email_delivery_status_display": labels[state],
            "email_delivery_verified": False}


def find_customer_by_email(email):
    return User.objects.filter(email__iexact=normalize_email(email)).first()


def provision_customer(*, email, full_name, phone, create_profile=True, email_verified=False):
    """Returns (user, created). A new account is pending activation (no
    usable password). An existing account is returned unchanged. Must run
    inside the caller's transaction (payments.services.fulfill)."""
    email = normalize_email(email)
    existing = find_customer_by_email(email)
    if existing is not None:
        return existing, False

    try:
        with transaction.atomic():
            user = User.objects.create_user(
                email=email,
                password=None,
                full_name=full_name.strip(),
                phone=phone.strip(),
                role=User.Role.CUSTOMER,
                is_active=True,
                email_verified=email_verified,
                must_change_password=True,
            )
            CustomerOnboarding.objects.create(user=user)
            if create_profile:
                from profiles.models import Profile
                Profile.ensure_for_user(user)
    except IntegrityError:
        existing = find_customer_by_email(email)
        if existing is None:
            raise
        return existing, False
    logger.info("onboarding.account_created user_id=%s", user.pk)
    return user, True


def ensure_recipient_accounts(order):
    """Link each paid allocation to one reusable account/profile.

    Checkout snapshots never overwrite an existing person's contact details,
    password or profile. Each allocation is retained even for repeated emails.
    """
    from profiles.models import Profile

    if order.replacement_for_id:
        # A paid replacement already contains the verified existing account and target.
        return
    for recipient in sorted(order.recipients.all(), key=lambda r: normalize_email(r.email)):
        if recipient.repeat_source_id:
            from orders.repeat_purchases import validate_repeat_source
            source = validate_repeat_source(recipient.repeat_source_id, order.customer.email,
                                            card_type=recipient.card_type or None, buyer_id=order.customer_id)
            recipient.user = source.user
            recipient.profile = source.profile
            recipient.save(update_fields=["user", "profile", "updated_at"])
            continue
        user = recipient.user
        if user is None:
            user, _ = provision_customer(email=recipient.email, full_name=recipient.name, phone=recipient.phone or "")
        # Evaluate before linking the new allocation; its presence is not
        # proof that this purchaser completed recipient activation.
        from .roles import is_recipient
        user = User.objects.select_for_update(no_key=True).get(pk=user.pk)
        if user.orders.exists() and not is_recipient(user):
            user.recipient_setup_required = True
            user.save(update_fields=["recipient_setup_required"])
            CustomerOnboarding.objects.get_or_create(user=user)
        profile = Profile.ensure_for_user(user)
        recipient.user = user
        recipient.profile = profile
        recipient.save(update_fields=["user", "profile", "updated_at"])
        CustomerOnboarding.objects.filter(user=user, source_order__isnull=True).update(source_order=order)


def eligible_activation_recipients():
    """Paid order allocations, the authority for recipient account emails.

    Owning or paying for an order alone never makes an account eligible.
    Keep purchaser onboarding audit records without treating them as invites.
    """
    from orders.models import Order, OrderRecipient

    return OrderRecipient.objects.filter(order__payment_status=Order.PaymentStatus.PAID, user__isnull=False)


def username_for(user):
    # A purchaser can log in with email without owning a digital profile.
    # Rendering account-setup emails or checking tokens must not create one.
    from profiles.models import Profile
    return Profile.objects.filter(user=user).values_list("username", flat=True).first() or user.email


def _activation_url(raw_token):
    from .emails import _frontend_link

    return _frontend_link("/set-password", raw_token)


def _render_activation(user, raw_token, order):
    name = user.full_name or user.email
    hours = settings.ACCOUNT_ACTIVATION_LINK_HOURS
    action_url = _activation_url(raw_token)
    if action_url is None:
        raise ValueError("Secure account activation delivery is not configured.")
    context = {
        # accounts/emails/base.html's layout fields
        "subject": ACTIVATION_SUBJECT,
        "heading": "Your customer account is ready!",
        "name": name,
        "action_url": action_url,
        "action_label": "Set Your Password",
        "expires_text": f"{hours} hours" if hours != 1 else "1 hour",
        # this email's own fields
        "customer_name": name,
        "is_recipient": user.order_recipients.exists() or user.nfc_cards.exists(),
        "username": username_for(user),
        "order_number": order.order_number if order is not None else "",
        **_email_product_context(user, order),
    }
    return (
        render_to_string("accounts/emails/account_activation.html", context),
        render_to_string("accounts/emails/account_activation.txt", context),
    )


def smtp_configured():
    """SMTP host from the environment (EMAIL_HOST) or Admin Settings > Email."""
    from website_content.models import EmailSettings

    row = EmailSettings.objects.first()
    return bool(getattr(settings, "EMAIL_HOST", "") or (row and row.smtp_host))


def _send_via_django(to_email, subject, html, text):
    from django.core.mail import EmailMultiAlternatives

    from .emails import _email_connection_and_sender

    connection_, from_email = _email_connection_and_sender()
    message = EmailMultiAlternatives(subject, text, from_email, [to_email], connection=connection_)
    message.attach_alternative(html, "text/html")
    return message.send(fail_silently=False) > 0


def send_email(to_email, subject, html, text, log_context):
    """Brevo when configured (production, where SMTP ports are blocked); if
    Brevo is missing or rejects the message (e.g. an invalid API key) and
    SMTP is configured, SMTP is tried next; otherwise Django's mail path
    (console locally, locmem in tests). Returns True on success; raises on an
    SMTP error or permanent recipient rejection. A permanently blocked
    recipient is never retried through SMTP. Never logs the body.
    send_brevo_email logs Brevo's own
    rejection status and recognized error code for diagnosis."""
    from .emails import send_brevo_email

    if settings.BREVO_API_KEY:
        if send_brevo_email(to_email, subject, html, text, log_context, raise_permanent=True):
            return True
        if not smtp_configured():
            return False
        logger.warning("email.fallback_to_smtp %s", log_context)
    return _send_via_django(to_email, subject, html, text)


def real_delivery_available():
    """False when the only "delivery" would be Django's console backend
    (prints the email to the server log) — used where showing success
    without a real email would mislead, like checkout OTP. Locmem (tests) and
    any real backend count as available; ALLOW_CONSOLE_EMAIL_OTP opts a
    developer into console output deliberately."""
    if settings.BREVO_API_KEY or smtp_configured():
        return True
    if settings.EMAIL_BACKEND == "django.core.mail.backends.console.EmailBackend":
        return bool(getattr(settings, "ALLOW_CONSOLE_EMAIL_OTP", False))
    return True


def _send(user, subject, html, text):
    return send_email(user.email, subject, html, text, f"purpose=activation user_id={user.pk}")


def deliver_activation_email(onboarding_id, raw_token, *, issued_at=None):
    """Sends the activation email with retries and records every attempt on
    CustomerOnboarding. Never raises, never logs the link."""
    onboarding = CustomerOnboarding.objects.select_related("user", "source_order").filter(pk=onboarding_id).first()
    if onboarding is None:
        return False
    if issued_at is not None and (
        onboarding.credentials_issued_at != issued_at
        or onboarding.email_status != CustomerOnboarding.EmailStatus.PENDING
    ):
        return False
    # A resend can supersede this worker while it is queued, sleeping between
    # attempts, or waiting for its provider. It must never send another attempt
    # or replace the newer link's delivery evidence after that happens.
    current_rows = CustomerOnboarding.objects.filter(
        pk=onboarding.pk, credentials_issued_at=onboarding.credentials_issued_at,
    )
    if issued_at is not None:
        credential_id, _ = EmailOTP._split_token(raw_token)
        # Purchaser recovery can replace a recipient link without changing
        # this recipient audit row's timestamp. Its stale worker must not
        # record acceptance/failure for the replacement credential.
        current_rows = current_rows.filter(user__otps__pk=credential_id, user__otps__is_used=False)
    user = onboarding.user
    if not user.is_active or (not user.must_change_password and not user.recipient_setup_required) or not eligible_activation_recipients().filter(user=user).exists():
        return False

    def current_link_eligible():
        if issued_at is None:
            return True
        return (
            EmailOTP.check_activation_link(raw_token)[0] == EmailOTP.LINK_VALID
            and eligible_activation_recipients().filter(
                user=user, order_id=onboarding.source_order_id,
                order__transactions__status="PAID",
            ).exclude(order__status="CANCELLED").exists()
        )

    if not current_link_eligible():
        return False
    if (
        settings.DJANGO_ENV == "production"
        and not settings.BREVO_API_KEY
        and not smtp_configured()
        and settings.EMAIL_BACKEND == "django.core.mail.backends.console.EmailBackend"
    ):
        current_rows.update(
            email_status=CustomerOnboarding.EmailStatus.FAILED,
            email_last_error="Email delivery is not configured",
        )
        logger.warning("onboarding.email_delivery_unavailable user_id=%s", user.pk)
        return False
    try:
        html, text = _render_activation(user, raw_token, onboarding.source_order)
    except Exception as exc:  # noqa: BLE001 — recorded, never propagated
        error_text = type(exc).__name__
        current_rows.update(
            email_status=CustomerOnboarding.EmailStatus.FAILED,
            email_last_error=error_text[:255],
        )
        logger.warning("onboarding.email_failed user_id=%s reason=%s", user.pk, error_text)
        return False
    delays = (0, *EMAIL_RETRY_DELAYS_SECONDS)
    error_text = ""
    for attempt, delay in enumerate(delays, start=1):
        if delay and not getattr(settings, "ONBOARDING_EMAIL_SYNC", False):
            time.sleep(delay)
        if not current_rows.filter(Q(user__must_change_password=True) | Q(user__recipient_setup_required=True), user__is_active=True).exists():
            return False
        if not current_link_eligible():
            return False
        try:
            ok = _send(user, ACTIVATION_SUBJECT, html, text)
            error_text = "" if ok else "Email provider rejected the message"
        except PermanentEmailDeliveryError as exc:
            error_text = exc.code
            current_rows.update(email_attempts=onboarding.email_attempts + attempt)
            logger.warning("onboarding.email_failed user_id=%s attempt=%s reason=%s", user.pk, attempt, error_text)
            break
        except Exception as exc:  # noqa: BLE001 — recorded, never propagated
            ok, error_text = False, type(exc).__name__
        current_rows.update(email_attempts=onboarding.email_attempts + attempt)
        if ok:
            from orders.models import OrderRecipient

            accepted_at = timezone.now()
            with transaction.atomic():
                recorded = current_rows.update(
                    email_status=CustomerOnboarding.EmailStatus.SENT, email_sent_at=accepted_at, email_last_error=""
                )
                if recorded:
                    # This order's account-ready notice has been accepted.
                    # Completing setup must not cause a repeat Processing save
                    # to send a second, token-free notice for the same slots.
                    OrderRecipient.objects.filter(order_id=onboarding.source_order_id, user=user).update(
                        invitation_status=OrderRecipient.InvitationStatus.SENT, invitation_sent_at=accepted_at,
                    )
            if not recorded:
                return False
            logger.info("onboarding.email_sent user_id=%s attempt=%s", user.pk, attempt)
            return True
        logger.warning("onboarding.email_failed user_id=%s attempt=%s reason=%s", user.pk, attempt, error_text)
    current_rows.update(
        email_status=CustomerOnboarding.EmailStatus.FAILED, email_last_error=error_text[:255]
    )
    return False


def _dispatch_after_commit(deliver, *args, sync=False, on_failure=None, on_uncertain=None):
    """Runs account email delivery after the current transaction commits —
    in a background thread normally, inline when ONBOARDING_EMAIL_SYNC is
    set (tests). The request never waits on email."""

    def failed(exc, *, definitely_unsent=False):
        reason = type(exc).__name__
        logger.warning("onboarding.email_dispatch_failed reason=%s", reason)
        # Once invoked, the provider may have accepted a message before a
        # later exception. Only a failed thread start proves no send began.
        callback = on_failure if definitely_unsent else on_uncertain
        if callback is not None:
            try:
                callback(reason)
            except Exception as record_error:
                logger.warning("onboarding.email_failure_record_failed reason=%s", type(record_error).__name__)

    def invoke():
        try:
            deliver(*args)
        except Exception as exc:
            # Credentials may occur in an email provider's exception text.
            # Report only the class, including failures before rendering.
            failed(exc)

    def run():
        try:
            invoke()
        finally:
            connection.close()

    def start():
        try:
            if sync or getattr(settings, "ONBOARDING_EMAIL_SYNC", False):
                invoke()
            else:
                threading.Thread(target=run, daemon=True).start()
        except Exception as exc:
            failed(exc, definitely_unsent=True)

    transaction.on_commit(start, robust=True)


def dispatch_activation_email(onboarding_id, raw_token, *, sync=False, issued_at=None):
    def pending_rows():
        rows = CustomerOnboarding.objects.filter(pk=onboarding_id, email_status=CustomerOnboarding.EmailStatus.PENDING)
        if issued_at is not None:
            rows = rows.filter(credentials_issued_at=issued_at)
        return rows

    def failed(reason):
        pending_rows().update(email_status=CustomerOnboarding.EmailStatus.FAILED, email_last_error=reason)

    def uncertain(_reason):
        pending_rows().update(email_last_error="dispatch_outcome_unknown")

    def deliver_current():
        return deliver_activation_email(onboarding_id, raw_token, issued_at=issued_at)

    _dispatch_after_commit(deliver_current, sync=sync,
                           on_failure=failed, on_uncertain=uncertain)


def _issue_and_dispatch(onboarding, *, sync=False):
    raw_token = EmailOTP.issue_activation_link(onboarding.user, settings.ACCOUNT_ACTIVATION_LINK_HOURS)
    issued_at = timezone.now()
    CustomerOnboarding.objects.filter(pk=onboarding.pk).update(
        credentials_issued_at=issued_at,
        email_status=CustomerOnboarding.EmailStatus.PENDING,
        email_last_error="",
        email_sent_at=None,
    )
    dispatch_activation_email(onboarding.pk, raw_token, sync=sync, issued_at=issued_at)


def _has_permanent_login(user):
    if user.must_change_password:
        return False
    return (user.email_verified and user.has_usable_password()) or bool(
        user.google_id and settings.GOOGLE_OAUTH_CLIENT_ID
    )


def recipient_setup_started(user):
    """A live paid allocation whose recipient setup was started by Processing."""
    from orders.models import Order

    source_order_ids = CustomerOnboarding.objects.filter(
        user=user, credentials_issued_at__isnull=False,
    ).values("source_order_id")
    return eligible_activation_recipients().filter(
        user=user, order_id__in=source_order_ids, order__confirmed_at__isnull=False,
        order__transactions__status=Order.PaymentStatus.PAID,
    ).exclude(order__status__in=(Order.Status.PENDING, Order.Status.CANCELLED)).exists()


def _start_activation_for_user(user, *, order, sync=False):
    with transaction.atomic():
        # Re-read activation state under a lock: completing setup while an
        # admin starts Processing cannot issue a fresh link for an active user.
        user = User.objects.select_for_update(no_key=True).get(pk=user.pk)
        if not user.is_active or user.role != User.Role.CUSTOMER:
            return "no_onboarding"
        has_login = _has_permanent_login(user)
        if not user.recipient_activation_pending:
            if has_login or user.pk != order.customer_id:
                return "active"
            # A self-buyer with no supported credential still needs a setup
            # link, even if their account did not previously require one.
            if order.status != order.Status.PROCESSING:
                return "no_onboarding"
            user.recipient_setup_required = True
            user.save(update_fields=["recipient_setup_required"])
        elif has_login:
            if order.status != order.Status.PROCESSING or not order.transactions.filter(status=order.PaymentStatus.PAID).exists():
                return "no_onboarding"
            user.recipient_setup_required = False
            user.save(update_fields=["recipient_setup_required"])
            EmailOTP._supersede(user, EmailOTP.Purpose.ACTIVATE)
            return "active"
        onboarding, _ = CustomerOnboarding.objects.select_for_update().get_or_create(user=user)
        if onboarding.credentials_issued_at is not None:
            if onboarding.email_status != CustomerOnboarding.EmailStatus.FAILED:
                return "already_sent"
            if onboarding.email_last_error in PERMANENT_RECIPIENT_FAILURE_CODES:
                return "failed"
        if onboarding.source_order_id != order.pk:
            onboarding.source_order = order
            onboarding.save(update_fields=["source_order"])
        _issue_and_dispatch(onboarding, sync=sync)
    logger.info("onboarding.activation_started user_id=%s order=%s", user.pk, order.pk)
    return "sent"


def _email_product_context(user, order):
    from common.card_products import DIGITAL_CARD_TYPES, recipient_card_type
    types = {recipient_card_type(row) for row in order.recipients.filter(user=user).select_related("order", "assigned_card")} if order else set()
    if not types and order is not None:
        types = set(order.items.values_list("card_type", flat=True))
    return {
        "review_only": types == {"REVIEW"},
        "has_review": "REVIEW" in types,
        "has_digital": bool(types.intersection(DIGITAL_CARD_TYPES)),
    }


def _render_card_ready(user, order):
    name = user.full_name or user.email
    purchaser_recipient = order is not None and order.customer_id == user.pk
    products = _email_product_context(user, order)
    dashboard_path = "/google-review" if products["review_only"] else "/dashboard"
    base = settings.FRONTEND_URL.rstrip("/")
    context = {
        # The notice uses ordinary app routes. The base template reserves
        # action_url for links that have a single-use expiry notice.
        "subject": CARD_READY_SUBJECT,
        "heading": "Your customer account is ready!" if purchaser_recipient else "Your NFC card is ready",
        "name": name,
        # this email's own fields
        "customer_name": name,
        "login_email": user.email,
        "login_url": f"{base}/login",
        "dashboard_url": f"{base}{dashboard_path}",
        "purchaser_recipient": purchaser_recipient,
        "order_number": order.order_number if order is not None else "",
        **products,
    }
    return (
        render_to_string("accounts/emails/card_ready.html", context),
        render_to_string("accounts/emails/card_ready.txt", context),
    )


def queue_card_assignment_emails(*cards):
    """Send one activation notice per recipient for the newly assigned digital cards."""
    from common.card_products import DIGITAL_CARD_TYPES

    assignments_by_user = {}
    for card in cards:
        if card.card_type in DIGITAL_CARD_TYPES:
            assignments_by_user.setdefault(card.user_id, {})[card.pk] = card.assigned_on
    for user_id, assignments in assignments_by_user.items():
        _dispatch_after_commit(_deliver_card_assignment_email, user_id, assignments)


def _deliver_card_assignment_email(user_id, assignments):
    from nfc_cards.models import NfcCard

    current_cards = NfcCard.objects.filter(
        pk__in=assignments, user_id=user_id, status=NfcCard.Status.ASSIGNED,
    ).select_related("user")
    cards = [card for card in current_cards if card.assigned_on == assignments[card.pk]]
    if not cards:
        return
    user = cards[0].user
    card_name = DIGITAL_CARD_NAME if all(card.card_type == DIGITAL_CARD_TYPE for card in cards) else "NFC card"
    if len(cards) == 1:
        message = f"Your {card_name} has been successfully assigned to your account. Please visit your Customer Dashboard and activate your card."
    else:
        message = f"Your {card_name}s have been successfully assigned to your account. Please visit your Customer Dashboard and activate your cards."
    context = {
        "subject": CARD_ASSIGNMENT_SUBJECT,
        "heading": CARD_ASSIGNMENT_SUBJECT,
        "name": user.full_name or user.email,
        "assignment_url": f"{settings.FRONTEND_URL.rstrip('/')}/my-card",
        "assignment_message": message,
    }
    html = render_to_string("accounts/emails/card_ready.html", context)
    text = render_to_string("accounts/emails/card_ready.txt", context)
    if not send_email(normalize_email(user.email), CARD_ASSIGNMENT_SUBJECT, html, text, f"purpose=card_assignment user_id={user_id}"):
        logger.warning("onboarding.card_assignment_email_rejected user_id=%s", user_id)


def deliver_card_ready_email(recipient_id):
    """Tells an already-activated recipient account that a card is allocated
    to it and its Customer Dashboard is available. Contains no password or
    token — the existing password is never reset. Retries like the
    activation email; the outcome is recorded on the OrderRecipient row.
    Never raises."""
    from orders.models import OrderRecipient

    allocation = OrderRecipient.objects.select_related("user", "order").filter(pk=recipient_id).first()
    if allocation is None or allocation.user is None or allocation.user.recipient_activation_pending:
        return False
    if allocation.invitation_status == OrderRecipient.InvitationStatus.SENT:
        return True
    user = allocation.user
    error_text = ""
    try:
        html, text = _render_card_ready(user, allocation.order)
    except Exception as exc:  # noqa: BLE001 — recorded, never propagated
        html = text = None
        error_text = type(exc).__name__
    if html is not None:
        for attempt, delay in enumerate((0, *EMAIL_RETRY_DELAYS_SECONDS), start=1):
            if delay and not getattr(settings, "ONBOARDING_EMAIL_SYNC", False):
                time.sleep(delay)
            try:
                ok = send_email(user.email, CARD_READY_SUBJECT, html, text, f"purpose=card_ready user_id={user.pk}")
                error_text = "" if ok else "Email provider rejected the message"
            except PermanentEmailDeliveryError as exc:
                error_text = exc.code
                break
            except Exception as exc:  # noqa: BLE001 — recorded, never propagated
                ok, error_text = False, type(exc).__name__
            if ok:
                _card_ready_claim_rows(allocation).update(
                    invitation_status=OrderRecipient.InvitationStatus.SENT, invitation_sent_at=timezone.now()
                )
                logger.info("onboarding.card_ready_sent user_id=%s order_id=%s attempt=%s", user.pk, allocation.order_id, attempt)
                return True
    # Clearing the claim lets a later move into Processing retry it.
    _card_ready_claim_rows(allocation).update(
        invitation_status=OrderRecipient.InvitationStatus.FAILED, invitation_sent_at=None
    )
    logger.warning("onboarding.card_ready_failed user_id=%s order_id=%s reason=%s", user.pk, allocation.order_id, error_text)
    return False


def _card_ready_claim_rows(allocation):
    """One claimed message covers every slot held by this account on the order."""
    from orders.models import OrderRecipient
    if allocation.invitation_sent_at is None:
        return OrderRecipient.objects.filter(pk=allocation.pk)
    return OrderRecipient.objects.filter(
        order_id=allocation.order_id, user_id=allocation.user_id,
        invitation_status=OrderRecipient.InvitationStatus.PENDING,
        invitation_sent_at=allocation.invitation_sent_at,
    )


def _notify_card_ready(user, *, order, sync=False):
    """An already-activated account gained a card on this order: send one
    card-ready email (no credentials) per allocation, claimed under a row
    lock so a repeated status change can't send it twice."""
    from orders.models import OrderRecipient

    with transaction.atomic():
        claimable = list(
            OrderRecipient.objects.select_for_update()
            .filter(order=order, user=user, invitation_sent_at__isnull=True)
            .values_list("pk", flat=True)
        )
        if not claimable:
            return
        claimed_at = timezone.now()
        OrderRecipient.objects.filter(pk__in=claimable).update(
            invitation_status=OrderRecipient.InvitationStatus.PENDING, invitation_sent_at=claimed_at
        )
        def failed(_reason):
            OrderRecipient.objects.filter(pk__in=claimable, invitation_status=OrderRecipient.InvitationStatus.PENDING,
                                          invitation_sent_at=claimed_at).update(
                invitation_status=OrderRecipient.InvitationStatus.FAILED, invitation_sent_at=None
            )
        # One email per account per order, even for several allocations.
        _dispatch_after_commit(deliver_card_ready_email, claimable[0], sync=sync, on_failure=failed)


def start_activation_for_order(order, *, sync=False):
    """Called when an admin moves a paid order to Processing. Returns what
    happened: "sent" (link issued and email queued), "already_sent" (this
    account's activation was already started — nothing sent again),
    "active" (an existing, activated account — its password is never
    touched; it gets a one-time card-ready email with an ordinary app link)
    or "no_onboarding"."""
    if order.payment_status != order.PaymentStatus.PAID:
        return "no_onboarding"
    ensure_recipient_accounts(order)
    # Deduplicate accounts across allocations; include the purchaser only
    # through an explicit recipient allocation on this paid order.
    users = {r.user_id: r.user for r in eligible_activation_recipients().filter(order=order).select_related("user")}
    statuses = []
    for user in sorted(users.values(), key=lambda u: normalize_email(u.email)):
        try:
            status = _start_activation_for_user(user, order=order, sync=sync)
            if status == "active":
                # Existing activated recipients retain their login and receive
                # a notice; initial recipient setup uses the activation branch.
                _notify_card_ready(user, order=order, sync=sync)
            statuses.append(status)
        except Exception as exc:
            logger.error("onboarding.activation_start_failed user_id=%s order_id=%s reason=%s", user.pk, order.pk, type(exc).__name__)
            statuses.append("failed")
    if "failed" in statuses:
        return "failed" if all(s == "failed" for s in statuses) else "partial_failure"
    for status in ("sent", "already_sent", "active"):
        if status in statuses:
            return status
    return "no_onboarding"


def reissue_and_send(user, *, sync=False):
    """Admin "Resend activation email": a fresh link (the old one stops
    working) for an account still pending activation. Returns False — and
    changes nothing — for activated accounts, purchaser-only accounts or
    recipients whose activation has not started yet."""
    with transaction.atomic():
        user = User.objects.select_for_update().get(pk=user.pk)
        if (not user.must_change_password and not user.recipient_setup_required) or not eligible_activation_recipients().filter(user=user).exists():
            return False
        onboarding = CustomerOnboarding.objects.select_for_update().filter(user=user).first()
        if onboarding is None or onboarding.credentials_issued_at is None:
            return False
        _issue_and_dispatch(onboarding, sync=sync)
    return True


def purchaser_setup_eligible(user):
    """Paid order owners needing setup, including owners who also receive cards.

    Recovery does not trust a historical email_verified flag: a fresh link
    delivered to the current inbox is the proof required to finish setup.
    """
    from django.db.models import Q
    from orders.models import Order

    if not user.is_active or user.role != User.Role.CUSTOMER or not user.must_change_password:
        return False
    return user.orders.filter(payment_status=Order.PaymentStatus.PAID).filter(
        Q(purchaser_email__iexact=user.email) | Q(purchaser_email=""),
    ).exists()


def _buyer_is_recipient(order):
    return order.recipients.filter(user_id=order.customer_id).exists()


def purchaser_setup_state(order):
    user = order.customer
    if _buyer_is_recipient(order):
        return "active" if _has_permanent_login(user) else "recipient"
    if not user.must_change_password:
        return "active"
    return "required" if purchaser_setup_eligible(user) else "recipient"


def deliver_purchaser_setup_email(user_id, raw_token):
    """Reuse Brevo/SMTP delivery after commit; never log setup credentials."""
    from .emails import _frontend_link

    user = User.objects.filter(pk=user_id).first()
    if user is None or not purchaser_setup_eligible(user):
        return False
    outcome, otp = EmailOTP.check_activation_link(raw_token, purpose=EmailOTP.Purpose.PURCHASER)
    if outcome != EmailOTP.LINK_VALID:
        return False
    if otp.email_status == EmailOTP.EmailStatus.SENT:
        return True
    current_rows = EmailOTP.objects.filter(pk=otp.pk, is_used=False)

    def failed(reason):
        current_rows.update(email_status=EmailOTP.EmailStatus.FAILED, email_last_error=reason)
        logger.warning("purchaser.setup.email_failed user_id=%s credential_id=%s reason=%s", user.pk, otp.pk, reason)
        return False
    # Console delivery would write the credential to logs. Unlike checkout
    # OTP development overrides, purchaser links must never use that backend.
    if (
        not settings.BREVO_API_KEY
        and not smtp_configured()
        and settings.EMAIL_BACKEND == "django.core.mail.backends.console.EmailBackend"
    ):
        logger.warning("purchaser.setup.delivery_unavailable user_id=%s", user.pk)
        return failed("delivery_unavailable")
    link = _frontend_link("/set-password", raw_token)
    if link is None:
        return failed("secure_link_unavailable")
    context = {
        "subject": "Set Up Your VR's Gateway Account",
        "heading": "Set up your purchaser account",
        "name": user.full_name or user.email,
        "action_url": f"{link}&purpose=purchaser",
        "action_label": "Set Your Password",
        "expires_text": "1 hour",
    }
    try:
        html = render_to_string("accounts/emails/purchaser_setup.html", context)
        text = render_to_string("accounts/emails/purchaser_setup.txt", context)
    except Exception as exc:
        return failed(type(exc).__name__)
    error_text = ""
    for attempt, delay in enumerate((0, *EMAIL_RETRY_DELAYS_SECONDS), start=1):
        if delay and not getattr(settings, "ONBOARDING_EMAIL_SYNC", False):
            time.sleep(delay)
        outcome, _ = EmailOTP.check_activation_link(raw_token, purpose=EmailOTP.Purpose.PURCHASER)
        if outcome != EmailOTP.LINK_VALID:
            return False
        current_rows.update(email_attempts=otp.email_attempts + attempt)
        try:
            delivered = send_email(user.email, context["subject"], html, text, f"purpose=purchaser_setup user_id={user.pk}")
            error_text = "" if delivered else "provider_rejected"
        except PermanentEmailDeliveryError as exc:
            return failed(exc.code)
        except Exception as exc:
            delivered = False
            error_text = type(exc).__name__
            logger.warning("purchaser.setup.email_failed user_id=%s reason=%s", user.pk, error_text)
        if delivered:
            recorded = current_rows.update(email_status=EmailOTP.EmailStatus.SENT, email_sent_at=timezone.now(), email_last_error="")
            logger.info("purchaser.setup.email_accepted user_id=%s credential_id=%s attempt=%s", user.pk, otp.pk, attempt)
            return bool(recorded)
    return failed(error_text)


def start_purchaser_setup(order, session, *, sync=False):
    """Schedule setup for purchaser-only orders after verified payment."""
    if (
        order.payment_status != order.PaymentStatus.PAID
        or session.status != session.Status.FULFILLED
        or session.order_id != order.pk
        or not session.email_verified
        or normalize_email(session.email) != normalize_email(order.customer.email)
        or _buyer_is_recipient(order)
    ):
        return False
    return _issue_purchaser_setup(order.customer_id, reissue=False, sync=sync)


def _issue_purchaser_setup(user_id, *, reissue, sync=False, failed_only=False):
    user = User.objects.filter(pk=user_id).first()
    if user is None or not purchaser_setup_eligible(user):
        return False
    with transaction.atomic():
        # Fulfillment already references this user through foreign keys.
        # PostgreSQL's NO KEY UPDATE serializes setup without conflicting
        # with another paid order's KEY SHARE reference to the same buyer.
        user = User.objects.select_for_update(no_key=True).filter(pk=user_id).first()
        if user is None or not purchaser_setup_eligible(user):
            return False
        if not reissue:
            previous = user.otps.filter(purpose=EmailOTP.Purpose.PURCHASER).order_by("-pk").first()
            if failed_only and (previous is None or previous.is_used):
                return False
            if previous is not None and (
                previous.email_status != EmailOTP.EmailStatus.FAILED
                or previous.email_last_error in PERMANENT_RECIPIENT_FAILURE_CODES
            ):
                logger.info("purchaser.setup.skipped user_id=%s reason=already_issued", user.pk)
                return False
            # An existing recipient setup email is already an account setup
            # path. A new purchase must not silently invalidate that link.
            if user.otps.filter(purpose=EmailOTP.Purpose.ACTIVATE, is_used=False, expires_at__gt=timezone.now()).exists():
                return False
        raw_token = EmailOTP.issue_purchaser_setup_link(user)
        credential_id, _ = EmailOTP._split_token(raw_token)
        current_rows = EmailOTP.objects.filter(pk=credential_id, is_used=False)
        current_rows.update(email_status=EmailOTP.EmailStatus.PENDING)

        def failed(reason):
            current_rows.filter(email_status=EmailOTP.EmailStatus.PENDING).update(
                email_status=EmailOTP.EmailStatus.FAILED, email_last_error=reason,
            )

        def uncertain(_reason):
            current_rows.filter(email_status=EmailOTP.EmailStatus.PENDING).update(email_last_error="dispatch_outcome_unknown")

        _dispatch_after_commit(deliver_purchaser_setup_email, user.pk, raw_token, sync=sync,
                               on_failure=failed, on_uncertain=uncertain)
    return True


def retry_purchaser_setup(user, *, sync=False):
    """Recover only a proven failed attempt, preserving queued/accepted links."""
    return _issue_purchaser_setup(user.pk, reissue=False, sync=sync, failed_only=True)


def request_purchaser_setup(email):
    user = find_customer_by_email(email)
    return user is not None and _issue_purchaser_setup(user.pk, reissue=True)
