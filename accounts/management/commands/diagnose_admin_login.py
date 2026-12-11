"""Credential-safe authentication diagnostics; all database writes roll back."""

import getpass
import hashlib
import json

from django.conf import settings
from django.contrib.auth import authenticate, get_user_model
from django.contrib.auth.backends import ModelBackend
from django.core.management.base import BaseCommand, CommandError
from django.db import connections, router, transaction


class Command(BaseCommand):
    help = "Diagnose admin login with one hidden password prompt; never commits changes."

    def add_arguments(self, parser):
        parser.add_argument("email")

    def handle(self, *args, **options):
        User = get_user_model()
        alias = router.db_for_read(User)
        connection = connections[alias]
        config = connection.settings_dict
        # Exclude credentials. Internal/external hostnames may differ, so this
        # fingerprint deliberately compares database name and database user.
        identity = {key: str(config.get(key, "")) for key in ("ENGINE", "NAME", "USER")}
        self.stdout.write(json.dumps({
            "database_alias": alias,
            "database_identity_sha256": hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest(),
            "database_engine": config["ENGINE"],
            "auth_user_model": settings.AUTH_USER_MODEL,
            "authentication_backends": settings.AUTHENTICATION_BACKENDS,
            "database_routers": settings.DATABASE_ROUTERS,
            "manager": type(User._default_manager).__module__ + "." + type(User._default_manager).__name__,
        }))
        matches = User._default_manager.using(alias).filter(email__iexact=options["email"].strip())
        if matches.count() != 1:
            raise CommandError("Expected exactly one matching account; check database identity and email spelling.")
        user = matches.get()
        password = getpass.getpass("Password (hidden, used for every check): ")
        if not password:
            raise CommandError("Password must not be empty.")
        # check_password can upgrade old hashes. authenticate can do the same.
        # Roll back every configured database, including routed writes.
        from contextlib import ExitStack

        with ExitStack() as stack:
            for name in connections:
                stack.enter_context(transaction.atomic(using=name))
            try:
                result = {
                    field: getattr(user, field)
                    for field in ("is_active", "is_staff", "is_superuser", "role", "email_verified", "must_change_password")
                }
                result["check_password"] = user.check_password(password)
                result["model_backend_allows_user"] = ModelBackend().user_can_authenticate(user)
                result["authenticate_email"] = authenticate(email=user.email, password=password) is not None
                result["authenticate_username"] = authenticate(username=user.get_username(), password=password) is not None
                self.stdout.write(json.dumps(result, sort_keys=True))
            finally:
                for name in connections:
                    transaction.set_rollback(True, using=name)
