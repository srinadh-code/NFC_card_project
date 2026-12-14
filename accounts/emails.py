import logging
import re
from urllib.parse import quote
from html import escape

import requests
from django.conf import settings
from django.core.mail import get_connection, send_mail
from django.template.loader import render_to_string


def _email_connection_and_sender():
    """Admin-configured SMTP host/port/from-address (Settings > Email)
    override the server's env-configured defaults for real, live-sent mail
    when set — auth credentials stay env-only (EMAIL_HOST_USER/PASSWORD),
    same "no credential in an admin-editable row" rule as Payment Settings.
    Returns (connection, from_email); connection is None to mean "use
    Django's default backend/settings" when nothing has been configured."""
    from website_content.models import EmailSettings

    email_settings = EmailSettings.objects.first()
    if email_settings is None or not email_settings.smtp_host:
        return None, settings.DEFAULT_FROM_EMAIL

    # EMAIL_HOST_USER/PASSWORD/USE_TLS only exist on `settings` at all when
    # EMAIL_HOST was set at process start (see config/settings.py) — getattr
    # with a default avoids an AttributeError when only the DB-configured
    # host is being used without any env SMTP config present.
    connection = get_connection(
        backend="django.core.mail.backends.smtp.EmailBackend",
        host=email_settings.smtp_host,
        port=email_settings.smtp_port or 587,
        username=getattr(settings, "EMAIL_HOST_USER", ""),
        password=getattr(settings, "EMAIL_HOST_PASSWORD", ""),
        use_tls=getattr(settings, "EMAIL_USE_TLS", True),
    )
    from_email = email_settings.from_address or settings.DEFAULT_FROM_EMAIL
    return connection, from_email

logger = logging.getLogger("accounts.email")


def send_order_confirmation_email(user, order):
    """Send the purchaser a private tracking link after the order commits.

    Reuse the existing Brevo/SMTP delivery and never include recipient
    account credentials. The checkout contact snapshot stays authoritative.
    """
    from .onboarding import send_email

    order_number = order.order_number or f"ORD{order.pk:06d}"
    tracking_link = f"{settings.FRONTEND_URL}/track-order?order=ORD{order.pk:06d}&token={order.tracking_token}"
    greeting = order.purchaser_name or user.full_name or user.email
    text = (
        f"Hi {greeting},\n\n"
        f"Thanks for your order - {order_number} has been placed.\n\n"
        f"Track your order:\n{tracking_link}\n\n"
        "This link is private to your order - please don't share it."
    )
    html = (
        render_to_string("accounts/emails/logo.html") +
        f"<p>Hi {escape(greeting)},</p>"
        f"<p>Thanks for your order - <strong>{escape(order_number)}</strong> has been placed.</p>"
        f'<p><a href="{escape(tracking_link)}">Track Your Order</a></p>'
        "<p>This link is private to your order - please don't share it.</p>"
    )
    try:
        return send_email(
            order.purchaser_email or user.email,
            f"Your VR's GATEWAY order {order_number} is confirmed",
            html, text, f"purpose=order_confirmation order_id={order.pk}",
        )
    except Exception as exc:
        logger.error("email.order_confirmation.send_failed order_id=%s error=%s", order.pk, type(exc).__name__)
        return False


BREVO_API_URL = "https://api.brevo.com/v3/smtp/email"
BREVO_TIMEOUT_SECONDS = 10
BREVO_MESSAGE_ID_RE = re.compile(r"<[A-Za-z0-9._+-]{1,160}@[A-Za-z0-9.-]{1,100}>")
BREVO_SAFE_ERROR_CODES = frozenset({
    "unauthorized", "invalid_parameter", "missing_parameter", "bad_request",
    "not_enough_credits", "permission_denied", "method_not_allowed",
    "duplicate_parameter", "document_not_found", "account_under_validation",
    "recipient_blocked", "recipient_bounced", "recipient_unsubscribed",
})
PERMANENT_RECIPIENT_FAILURE_CODES = frozenset({
    "recipient_blocked", "recipient_bounced", "recipient_unsubscribed",
})


class PermanentEmailDeliveryError(Exception):
    """A provider-confirmed recipient rejection; retrying cannot repair it."""

    def __init__(self, code):
        self.code = code if code in PERMANENT_RECIPIENT_FAILURE_CODES else "recipient_blocked"
        super().__init__(self.code)


def _permanent_recipient_failure(detail):
    if not isinstance(detail, dict):
        return None
    code = detail.get("code")
    if isinstance(code, str) and code in PERMANENT_RECIPIENT_FAILURE_CODES:
        return code
    # Some recipient rejections use invalid_parameter with a reason. Inspect
    # it only for classification; never copy free-form provider text to logs.
    message = detail.get("message")
    if code != "invalid_parameter" or not isinstance(message, str):
        return None
    message = message.lower()
    # Account/API configuration and temporary deferrals are not permanent
    # recipient suppression, even when the response contains "email blocked".
    if any(word in message for word in (
        "sender", "account", "api", "service", "temporar", "greylist", "graylist",
        "defer", "retry", "try again", "rate limit", "throttl",
    )) or not any(word in message for word in ("recipient", "email", "mailbox")):
        return None
    if re.search(r"hard[ _-]?bounc", message):
        return "recipient_bounced"
    if "unsubscrib" in message:
        return "recipient_unsubscribed"
    if any(word in message for word in ("blacklist", "blocklist", "blocked", "suppress")):
        return "recipient_blocked"
    return None


def _frontend_link(path, token):
    """Absolute frontend URL carrying `token`, or None if FRONTEND_URL isn't
    HTTPS in production — a credential-bearing link must never be emailed
    over plain HTTP."""
    base = settings.FRONTEND_URL.rstrip("/")
    if settings.DJANGO_ENV == "production" and not base.startswith("https://"):
        logger.error("email.link.insecure_frontend_url — FRONTEND_URL must start with https:// in production")
        return None
    return f"{base}{path}?token={quote(token, safe='')}"


def _expires_text(minutes):
    if minutes % 60 == 0:
        hours = minutes // 60
        return f"{hours} hour{'s' if hours != 1 else ''}"
    return f"{minutes} minutes"


def send_brevo_email(to_email, subject, html_content, text_content, log_context, *, raise_permanent=False):
    """
    The one place that talks to Brevo's transactional-email HTTP API — used
    instead of Django's EMAIL_BACKEND/SMTP because Render blocks outbound
    SMTP ports on free instances while HTTPS always works. Returns True only
    if Brevo accepted the message (2xx). Reads nothing but
    BREVO_API_KEY/BREVO_SENDER_EMAIL/BREVO_SENDER_NAME from settings, so
    switching keys or providers is purely a configuration change. HTTP
    acceptance is not mailbox delivery. Retrying callers may opt into a
    typed exception for permanent recipient failures; ordinary callers keep
    the existing boolean contract.

    Logs only structural outcomes — the status and recognized error code —
    never the API key, the recipient's link/token, or the
    email body.
    """
    if not settings.BREVO_API_KEY:
        logger.warning("email.brevo.not_configured %s — set BREVO_API_KEY to enable delivery", log_context)
        return False

    sender = {"email": settings.BREVO_SENDER_EMAIL}
    if settings.BREVO_SENDER_NAME:
        sender["name"] = settings.BREVO_SENDER_NAME

    payload = {
        "sender": sender,
        "to": [{"email": to_email}],
        "subject": subject,
        "htmlContent": html_content,
        "textContent": text_content,
    }
    purpose = re.search(r"(?:^|\s)purpose=([a-z_]{1,40})(?:\s|$)", log_context)
    if purpose:
        payload["tags"] = [purpose.group(1)]

    try:
        response = requests.post(
            BREVO_API_URL,
            headers={
                "api-key": settings.BREVO_API_KEY,
                "Content-Type": "application/json",
                "accept": "application/json",
            },
            json=payload,
            timeout=BREVO_TIMEOUT_SECONDS,
        )
    except requests.Timeout:
        logger.error("email.brevo.timeout %s after=%ss", log_context, BREVO_TIMEOUT_SECONDS)
        return False
    except requests.RequestException as exc:
        logger.error("email.brevo.request_failed %s error=%s", log_context, type(exc).__name__)
        return False

    if not 200 <= response.status_code < 300:
        try:
            detail = response.json()
            code = detail.get("code") if isinstance(detail, dict) else None
        except ValueError:
            detail = None
            code = None
        # A provider's free-form message (or unexpected code) can echo the
        # submitted email body, including its credential-bearing link.
        safe_code = code if isinstance(code, str) and code in BREVO_SAFE_ERROR_CODES else "provider_error"
        logger.error(
            "email.brevo.rejected %s status=%s code=%s",
            log_context,
            response.status_code,
            safe_code,
        )
        permanent = _permanent_recipient_failure(detail)
        if raise_permanent and 400 <= response.status_code < 500 and response.status_code not in (408, 429) and permanent:
            raise PermanentEmailDeliveryError(permanent)
        return False

    try:
        detail = response.json()
    except ValueError:
        detail = None
    message_id = detail.get("messageId") if isinstance(detail, dict) else None
    # Only the provider's bounded message-id syntax is safe diagnostic data;
    # malformed responses must never echo message bodies or credentials.
    safe_message_id = message_id if isinstance(message_id, str) and BREVO_MESSAGE_ID_RE.fullmatch(message_id) else "unavailable"
    logger.info("email.brevo.accepted %s status=%s message_id=%s", log_context, response.status_code, safe_message_id)
    return True


def _send_link_email(user, *, template, subject, heading, action_label, path, token, lifetime_minutes, log_context):
    link = _frontend_link(path, token)
    if link is None:
        return False
    context = {
        "subject": subject,
        "heading": heading,
        "name": user.full_name or user.email,
        "action_url": link,
        "action_label": action_label,
        "expires_text": _expires_text(lifetime_minutes),
    }
    return send_brevo_email(
        user.email,
        subject,
        render_to_string(f"accounts/emails/{template}.html", context),
        render_to_string(f"accounts/emails/{template}.txt", context),
        log_context,
    )


def send_verification_email(user, raw_token):
    """Emails the account-verification link (frontend /verify-email page).
    `raw_token` comes straight from EmailOTP.issue_verification_link() —
    only its hash is stored, so it can't be re-read later."""
    from .models import EmailOTP

    return _send_link_email(
        user,
        template="verify_email",
        subject="Verify your VR's GATEWAY email address",
        heading="Confirm your email address",
        action_label="Verify Email",
        path="/verify-email",
        token=raw_token,
        lifetime_minutes=EmailOTP.VERIFY_LINK_LIFETIME_MINUTES,
        log_context=f"purpose=verify_email user_id={user.id}",
    )


def send_password_reset_otp_email(user, raw_code, lifetime_minutes):
    """Emails the 6-digit password-reset code. `raw_code` comes straight
    from EmailOTP.issue() — only its hash is stored. Callers must not let
    the result change the forgot-password response, which stays identical
    whether or not the account exists."""
    subject = "Your VR's GATEWAY password reset code"
    context = {
        "subject": subject,
        "heading": "Reset your password",
        "name": user.full_name or user.email,
        "code": raw_code,
        "expires_text": _expires_text(lifetime_minutes),
    }
    return send_brevo_email(
        user.email,
        subject,
        render_to_string("accounts/emails/reset_password_otp.html", context),
        render_to_string("accounts/emails/reset_password_otp.txt", context),
        f"purpose=reset_password_otp user_id={user.id}",
    )
