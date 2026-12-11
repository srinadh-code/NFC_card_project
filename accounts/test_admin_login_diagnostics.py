from io import StringIO
from unittest.mock import patch

from django.contrib.auth import authenticate
from django.core.management import call_command
from django.test import TestCase
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import AccessToken, RefreshToken

from accounts.models import User


class AdminLoginDiagnosticsTests(TestCase):
    def setUp(self):
        self.password = "Admin-Diagnostic-7!"
        self.user = User.objects.create_superuser("admin@example.com", self.password)

    def test_superuser_defaults_and_both_authentication_forms(self):
        self.assertTrue(self.user.is_active)
        self.assertTrue(self.user.is_staff)
        self.assertTrue(self.user.is_superuser)
        self.assertTrue(self.user.email_verified)
        self.assertFalse(self.user.must_change_password)
        self.assertEqual(self.user.role, User.Role.ADMIN)
        self.assertTrue(self.user.check_password(self.password))
        for key in ("email", "username"):
            self.assertEqual(authenticate(**{key: self.user.email}, password=self.password), self.user)

    def test_login_issues_tokens_and_admin_api_accepts_access(self):
        client = APIClient()
        response = client.post("/api/auth/login/", {"email": self.user.email, "password": self.password})
        self.assertEqual(response.status_code, 200)
        payload = response.json()["data"]
        self.assertEqual(str(AccessToken(payload["access"])["user_id"]), str(self.user.pk))
        self.assertEqual(str(RefreshToken(payload["refresh"])["user_id"]), str(self.user.pk))
        client.credentials(HTTP_AUTHORIZATION="Bearer " + payload["access"])
        self.assertEqual(client.get("/api/admin/dashboard/").status_code, 200)

    def test_inactive_password_matches_but_authentication_fails(self):
        self.user.is_active = False
        self.user.save(update_fields=["is_active"])
        self.assertTrue(self.user.check_password(self.password))
        self.assertIsNone(authenticate(email=self.user.email, password=self.password))

    def test_wrong_password_and_pending_activation_are_denied(self):
        client = APIClient()
        self.assertEqual(client.post("/api/auth/login/", {"email": self.user.email, "password": "wrong"}).status_code, 400)
        self.user.must_change_password = True
        self.user.save(update_fields=["must_change_password"])
        self.assertEqual(client.post("/api/auth/login/", {"email": self.user.email, "password": self.password}).status_code, 403)

    def test_customer_and_anonymous_cannot_access_admin(self):
        client = APIClient()
        self.assertIn(client.get("/api/admin/dashboard/").status_code, (401, 403))
        customer = User.objects.create_user("customer@example.com", self.password, email_verified=True)
        client.credentials(HTTP_AUTHORIZATION="Bearer " + str(RefreshToken.for_user(customer).access_token))
        self.assertEqual(client.get("/api/admin/dashboard/").status_code, 403)

    def test_diagnostic_does_not_expose_password_or_commit_hash_upgrade(self):
        output = StringIO()
        original = self.user.password
        with patch("accounts.management.commands.diagnose_admin_login.getpass.getpass", return_value=self.password):
            call_command("diagnose_admin_login", self.user.email, stdout=output)
        self.assertIn('"authenticate_email": true', output.getvalue())
        self.assertNotIn(self.password, output.getvalue())
        self.assertNotIn(original, output.getvalue())
        self.user.refresh_from_db()
        self.assertEqual(self.user.password, original)
