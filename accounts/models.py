import secrets
from datetime import timedelta

from django.contrib.auth.base_user import AbstractBaseUser, BaseUserManager
from django.contrib.auth.hashers import check_password, make_password
from django.contrib.auth.models import PermissionsMixin
from django.db import models, transaction
from django.utils import timezone


class UserManager(BaseUserManager):
    use_in_migrations = True

    def _create_user(self, email, password, **extra_fields):
        if not email:
            raise ValueError("Users must have an email address")
        email = self.normalize_email(email.strip()).lower()
        user = self.model(email=email, **extra_fields)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_user(self, email, password=None, **extra_fields):
        extra_fields.setdefault("is_staff", False)
        extra_fields.setdefault("is_superuser", False)
        extra_fields.setdefault("role", User.Role.CUSTOMER)
        return self._create_user(email, password, **extra_fields)

    def create_superuser(self, email, password=None, **extra_fields):
        extra_fields.setdefault("is_staff", True)
        extra_fields.setdefault("is_superuser", True)
        extra_fields.setdefault("is_active", True)
        extra_fields.setdefault("email_verified", True)
        extra_fields.setdefault("role", User.Role.ADMIN)

        if extra_fields.get("is_staff") is not True:
            raise ValueError("Superuser must have is_staff=True.")
        if extra_fields.get("is_superuser") is not True:
            raise ValueError("Superuser must have is_superuser=True.")

        return self._create_user(email, password, **extra_fields)


class User(AbstractBaseUser, PermissionsMixin):
    class Role(models.TextChoices):
        ADMIN = "ADMIN", "Admin"
        CUSTOMER = "CUSTOMER", "Customer"

    email = models.EmailField(unique=True, db_index=True)
    full_name = models.CharField(max_length=150, blank=True)
    phone = models.CharField(max_length=20, blank=True)
    role = models.CharField(max_length=10, choices=Role.choices, default=Role.CUSTOMER)
    avatar = models.ImageField(upload_to="avatars/", null=True, blank=True)

    # Google Sign-In linkage (see accounts/google_oauth.py, GoogleLoginView).
    # `google_id` is the token's stable `sub` claim — unique but nullable
    # since most accounts still sign up with email/password and never link
    # Google. `google_avatar_url` is the profile picture Google returned;
    # kept separate from `avatar` (a real uploaded ImageField) so linking a
    # Google account never overwrites a photo the user uploaded themselves.
    google_id = models.CharField(max_length=255, unique=True, null=True, blank=True)
    google_avatar_url = models.URLField(max_length=500, blank=True, default="")

    is_active = models.BooleanField(default=True)
    is_staff = models.BooleanField(default=False)
    email_verified = models.BooleanField(default=False)

    # Set on accounts created automatically from a paid checkout
    # (accounts/onboarding.py) until the customer sets their own password
    # through the emailed activation link. While set the account has no
    # usable password, login and Google sign-in are refused, password reset
    # is ignored and common.authentication rejects any JWT, so no customer
    # API is reachable before activation.
    must_change_password = models.BooleanField(default=False)
    # Purchaser login and initial recipient activation are separate capabilities.
    recipient_setup_required = models.BooleanField(default=False)
    # No longer used (the old emailed temporary password); kept so existing
    # rows and migrations stay valid.
    temporary_password_expires_at = models.DateTimeField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = UserManager()

    USERNAME_FIELD = "email"
    REQUIRED_FIELDS = []

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return self.email

    @property
    def recipient_activation_pending(self):
        return self.must_change_password or self.recipient_setup_required

    @property
    def avatar_url(self):
        if self.avatar:
            return self.avatar.url
        if self.google_avatar_url:
            return self.google_avatar_url
        seed = self.full_name or self.email
        return f"https://api.dicebear.com/7.x/initials/svg?seed={seed}"


class EmailOTP(models.Model):
    """One-time code for email verification and password reset. Both
    purposes are delivered by email (REGISTER via Django's EMAIL_BACKEND,
    RESET via Brevo's HTTP API — see accounts/emails.py) — there is no
    per-channel branching to track, unlike an earlier SMS-based revision of
    this model."""

    class Purpose(models.TextChoices):
        REGISTER = "REGISTER", "Register"
        RESET = "RESET", "Password Reset"
        ACTIVATE = "ACTIVATE", "Account Activation"
        PURCHASER = "PURCHASER", "Purchaser Account Setup"

    class EmailStatus(models.TextChoices):
        PENDING = "PENDING", "Queued"
        SENT = "SENT", "Accepted; delivery unverified"
        FAILED = "FAILED", "Failed"

    PURCHASER_LINK_LIFETIME_MINUTES = 60

    # Wrong-guess ceiling for `check_code()` — once reached the OTP is
    # locked out (is_used=True) and a fresh one must be requested. This is
    # the anti-brute-force control; the per-email OtpRequestThrottle
    # (common/throttling.py) only limits how often new OTPs can be
    # requested, not how many times an issued one can be guessed.
    MAX_ATTEMPTS = 5

    # Single source of truth for how long a RESET-purpose OTP stays valid —
    # both accounts/views.py (enforcement + the `expires_at` it returns) and
    # accounts/emails.py (the "expires in N minutes" wording in the email
    # itself) read this constant rather than hardcoding the number twice.
    # REGISTER-purpose OTPs are unaffected (EmailOTP.issue()'s own
    # lifetime_minutes=10 default still applies there).
    RESET_OTP_LIFETIME_MINUTES = 5

    # How long a granted password-reset authorization (see
    # `issue_reset_token`) stays usable after successful OTP verification —
    # deliberately short-lived and single-purpose, independent of the OTP's
    # own (shorter) expiry.
    RESET_TOKEN_LIFETIME_MINUTES = 10

    # Email-verification link lifetime (see issue_verification_link) — a
    # verification link can reasonably sit in an inbox for a day.
    VERIFY_LINK_LIFETIME_MINUTES = 24 * 60

    # Outcomes of check_verification_link() — VerifyEmailView maps each to
    # its own message so the page can say *why* a link didn't work.
    LINK_VALID = "valid"
    LINK_INVALID = "invalid"
    LINK_EXPIRED = "expired"
    LINK_ALREADY_VERIFIED = "already_verified"
    LINK_USED = "used"

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="otps")
    # Hashed with the same hasher as user passwords (django.contrib.auth.hashers)
    # rather than stored in plaintext — see generate_code()/issue()/check_code().
    code_hash = models.CharField(max_length=128)
    purpose = models.CharField(max_length=10, choices=Purpose.choices)
    attempts = models.PositiveSmallIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()
    is_used = models.BooleanField(default=False)

    # Purchaser setup needs delivery evidence independent of recipient
    # onboarding. Blank preserves unknown outcomes for historical links;
    # merely issuing a credential never proves that an email was accepted.
    email_status = models.CharField(max_length=10, choices=EmailStatus.choices, blank=True, default="")
    email_attempts = models.PositiveIntegerField(default=0)
    email_last_error = models.CharField(max_length=255, blank=True, default="")
    email_sent_at = models.DateTimeField(null=True, blank=True)

    # Set only once this OTP has been successfully verified for a RESET —
    # a hashed, single-use, short-lived authorization that ResetPasswordView
    # requires instead of re-accepting the raw OTP a second time. Blank/null
    # until verification grants it; cleared again the moment it's consumed
    # (see consume_reset_token()) so it can never be replayed.
    reset_token_hash = models.CharField(max_length=128, blank=True, default="")
    reset_token_expires_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        indexes = [models.Index(fields=["user", "purpose", "is_used"])]

    def __str__(self):
        return f"{self.user.email} [{self.purpose}]"

    @staticmethod
    def generate_code():
        return f"{secrets.randbelow(1_000_000):06d}"

    @classmethod
    def issue(cls, user, purpose, lifetime_minutes=10):
        """Supersedes any still-unused OTP of the same purpose, then issues a
        fresh one. Returns (otp, raw_code) — the raw code is never persisted,
        only its hash, so callers must send/return it to the user immediately
        (it cannot be read back from the returned `otp` afterwards)."""
        with transaction.atomic():
            User.objects.select_for_update(no_key=True).get(pk=user.pk)
            cls._supersede(user, purpose)
            raw_code = cls.generate_code()
            otp = cls.objects.create(
                user=user,
                code_hash=make_password(raw_code),
                purpose=purpose,
                expires_at=timezone.now() + timedelta(minutes=lifetime_minutes),
            )
            return otp, raw_code

    @classmethod
    def _supersede(cls, user, purpose):
        """Retires every outstanding code/link of `purpose` for `user` —
        including any reset authorization already granted on them — so only
        the most recently requested one can ever be used."""
        cls.objects.filter(user=user, purpose=purpose).filter(
            models.Q(is_used=False) | ~models.Q(reset_token_hash="")
        ).update(is_used=True, reset_token_hash="", reset_token_expires_at=None)

    @staticmethod
    def _split_token(raw_token):
        try:
            pk_str, raw_secret = raw_token.split(".", 1)
            return int(pk_str), raw_secret
        except (ValueError, AttributeError):
            return None, None

    @classmethod
    def issue_verification_link(cls, user):
        """Supersedes older verification links/codes and issues a fresh
        email-verification link token ("<pk>.<secret>"). Only the secret's
        hash is stored (in code_hash), so the raw token must be emailed
        immediately — it cannot be read back afterwards."""
        with transaction.atomic():
            User.objects.select_for_update(no_key=True).get(pk=user.pk)
            cls._supersede(user, cls.Purpose.REGISTER)
            raw_secret = secrets.token_urlsafe(32)
            otp = cls.objects.create(
                user=user,
                code_hash=make_password(raw_secret),
                purpose=cls.Purpose.REGISTER,
                expires_at=timezone.now() + timedelta(minutes=cls.VERIFY_LINK_LIFETIME_MINUTES),
            )
            return f"{otp.pk}.{raw_secret}"

    @classmethod
    def check_verification_link(cls, raw_token):
        """Returns (outcome, otp) for a verification link token. The secret
        is always checked first, so nothing about an account is revealed to
        anyone who doesn't hold its genuine link."""
        pk, raw_secret = cls._split_token(raw_token)
        if pk is None:
            return cls.LINK_INVALID, None
        otp = cls.objects.select_related("user").filter(pk=pk, purpose=cls.Purpose.REGISTER).first()
        if otp is None or not raw_secret or not check_password(raw_secret, otp.code_hash):
            return cls.LINK_INVALID, None
        if otp.user.email_verified:
            return cls.LINK_ALREADY_VERIFIED, otp
        if otp.is_used:  # superseded by a newer link
            return cls.LINK_INVALID, otp
        if otp.is_expired:
            return cls.LINK_EXPIRED, otp
        return cls.LINK_VALID, otp

    @classmethod
    def issue_activation_link(cls, user, lifetime_hours):
        """Supersedes any older activation link and issues a fresh single-use
        set-password link token ("<pk>.<secret>") for an account created from
        a paid order. Only the secret's hash is stored, so the raw token must
        be emailed immediately — it cannot be read back afterwards."""
        with transaction.atomic():
            User.objects.select_for_update(no_key=True).get(pk=user.pk)
            cls._supersede(user, cls.Purpose.ACTIVATE)
            if not user.recipient_setup_required:
                cls._supersede(user, cls.Purpose.PURCHASER)
            raw_secret = secrets.token_urlsafe(32)
            otp = cls.objects.create(
                user=user,
                code_hash=make_password(raw_secret),
                purpose=cls.Purpose.ACTIVATE,
                expires_at=timezone.now() + timedelta(hours=lifetime_hours),
            )
            return f"{otp.pk}.{raw_secret}"

    @classmethod
    def issue_purchaser_setup_link(cls, user):
        """A separate setup purpose; its secret is also bound to this inbox."""
        with transaction.atomic():
            User.objects.select_for_update(no_key=True).get(pk=user.pk)
            cls._supersede(user, cls.Purpose.PURCHASER)
            if not user.recipient_setup_required:
                cls._supersede(user, cls.Purpose.ACTIVATE)
            raw_secret = secrets.token_urlsafe(32)
            otp = cls.objects.create(
                user=user,
                code_hash=make_password(f"{user.email.strip().lower()}:{raw_secret}"),
                purpose=cls.Purpose.PURCHASER,
                expires_at=timezone.now() + timedelta(minutes=cls.PURCHASER_LINK_LIFETIME_MINUTES),
            )
            return f"{otp.pk}.{raw_secret}"

    @classmethod
    def check_activation_link(cls, raw_token, *, purpose=None):
        """Returns (outcome, otp) for a set-password link. The secret is
        checked first, so nothing about an account is revealed to anyone
        without its genuine link. A link that was used, or replaced by a
        newer one, is LINK_USED; the account being active already is
        LINK_USED too."""
        purpose = purpose or cls.Purpose.ACTIVATE
        if purpose not in (cls.Purpose.ACTIVATE, cls.Purpose.PURCHASER):
            return cls.LINK_INVALID, None
        pk, raw_secret = cls._split_token(raw_token)
        if pk is None:
            return cls.LINK_INVALID, None
        otp = cls.objects.select_related("user").filter(pk=pk, purpose=purpose).first()
        secret = f"{otp.user.email.strip().lower()}:{raw_secret}" if otp is not None and purpose == cls.Purpose.PURCHASER else raw_secret
        if otp is None or not raw_secret or not check_password(secret, otp.code_hash):
            return cls.LINK_INVALID, None
        pending = otp.user.must_change_password or (
            purpose == cls.Purpose.ACTIVATE and otp.user.recipient_setup_required
        )
        if otp.is_used or not pending:
            return cls.LINK_USED, otp
        if otp.is_expired:
            return cls.LINK_EXPIRED, otp
        if not otp.user.is_active:
            return cls.LINK_INVALID, None
        if purpose == cls.Purpose.PURCHASER:
            from .onboarding import purchaser_setup_eligible

            if not purchaser_setup_eligible(otp.user):
                return cls.LINK_INVALID, None
        return cls.LINK_VALID, otp

    @property
    def is_expired(self):
        return timezone.now() >= self.expires_at

    def is_valid(self):
        return not self.is_used and not self.is_expired and self.attempts < self.MAX_ATTEMPTS

    def check_code(self, raw_code):
        """Reserve each guess under a row lock, including stale callers.

        Return False normally so a failed guess commits its counter. The
        verification endpoint holds the account and OTP locks through the
        subsequent reset-token grant, preventing concurrent consumption.
        """
        with transaction.atomic():
            current = type(self).objects.select_for_update().get(pk=self.pk)
            self.attempts, self.is_used = current.attempts, current.is_used
            if not current.is_valid():
                return False
            self.attempts += 1
            matched = check_password(raw_code, current.code_hash)
            update_fields = ["attempts"]
            if not matched and self.attempts >= self.MAX_ATTEMPTS:
                self.is_used = True
                update_fields.append("is_used")
            self.save(update_fields=update_fields)
            return matched

    def issue_reset_token(self):
        """Called once, immediately after a successful RESET-purpose
        check_code(). Grants a short-lived, single-purpose authorization for
        ResetPasswordView, consumes this OTP (is_used=True) so it can't be
        re-verified, and returns the raw token — only its hash is stored."""
        raw_secret = secrets.token_urlsafe(32)
        self.reset_token_hash = make_password(raw_secret)
        self.reset_token_expires_at = timezone.now() + timedelta(minutes=self.RESET_TOKEN_LIFETIME_MINUTES)
        self.is_used = True
        self.save(update_fields=["reset_token_hash", "reset_token_expires_at", "is_used"])
        return f"{self.pk}.{raw_secret}"

    @classmethod
    def get_by_reset_token(cls, raw_token):
        """Resolves a token from issue_reset_token() back to its OTP row, or
        None if it's malformed, unknown, expired, or already consumed."""
        pk, raw_secret = cls._split_token(raw_token)
        if pk is None:
            return None

        try:
            otp = cls.objects.get(pk=pk, purpose=cls.Purpose.RESET)
        except cls.DoesNotExist:
            return None

        if (
            not otp.reset_token_hash
            or otp.reset_token_expires_at is None
            or timezone.now() >= otp.reset_token_expires_at
            or not check_password(raw_secret, otp.reset_token_hash)
        ):
            return None
        return otp

    def consume_reset_token(self):
        """Invalidates the reset authorization immediately after a successful
        password reset, so the same token can never be replayed."""
        self.reset_token_hash = ""
        self.reset_token_expires_at = None
        self.is_used = True
        self.save(update_fields=["reset_token_hash", "reset_token_expires_at", "is_used"])


class CustomerOnboarding(models.Model):
    """Audit/delivery record for an account created automatically from a
    paid order (accounts/onboarding.py) — what the admin order details and
    "Account Activation" view read. Never holds a password or link token in
    any form; a failed or lost activation email is recovered by issuing a
    new link (which retires the old one).

    `credentials_issued_at` is when the latest set-password link was issued
    (first time: when an admin moved the order to Processing)."""

    class AccountStatus(models.TextChoices):
        PENDING_PROCESSING = "PENDING_PROCESSING", "Pending Processing"
        EMAIL_QUEUED = "EMAIL_QUEUED", "Activation email queued"
        EMAIL_SENT = "EMAIL_SENT", "Email accepted; delivery unverified"
        EMAIL_FAILED = "EMAIL_FAILED", "Activation Email Failed"
        ACTIVATED = "ACTIVATED", "Account Activated"

    class EmailStatus(models.TextChoices):
        PENDING = "PENDING", "Pending"
        SENT = "SENT", "Sent"
        FAILED = "FAILED", "Failed"

    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name="onboarding")
    source_order = models.ForeignKey(
        "orders.Order", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    email_status = models.CharField(max_length=10, choices=EmailStatus.choices, default=EmailStatus.PENDING)
    email_attempts = models.PositiveIntegerField(default=0)
    # Exception class/short reason only — never message bodies or credentials.
    email_last_error = models.CharField(max_length=255, blank=True, default="")
    email_sent_at = models.DateTimeField(null=True, blank=True)
    credentials_issued_at = models.DateTimeField(null=True, blank=True)
    password_set_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"Onboarding for {self.user.email}"

    @property
    def account_status(self):
        if not self.user.must_change_password and not self.user.recipient_setup_required:
            return self.AccountStatus.ACTIVATED
        if self.credentials_issued_at is None:
            return self.AccountStatus.PENDING_PROCESSING
        if self.email_status == self.EmailStatus.FAILED:
            return self.AccountStatus.EMAIL_FAILED
        if self.email_status == self.EmailStatus.PENDING:
            return self.AccountStatus.EMAIL_QUEUED
        return self.AccountStatus.EMAIL_SENT
