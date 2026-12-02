import re
from urllib.parse import urlparse

from allauth.account.models import EmailAddress
from django.core import mail
from django.test import TestCase, override_settings
from django.urls import reverse

from .models import User


@override_settings(
    STORAGES={
        "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
        "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
    },
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
)
class AllauthAuthenticationTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username="jordan",
            email="jordan@example.com",
            password="Correct-Horse-Battery-1",
        )
        EmailAddress.objects.create(
            user=self.user,
            email=self.user.email,
            primary=True,
            verified=True,
        )

    def test_login_accepts_username_or_case_insensitive_email(self):
        for identifier in ("jordan", "JORDAN@EXAMPLE.COM"):
            with self.subTest(identifier=identifier):
                response = self.client.post(
                    reverse("account_login"),
                    {"login": identifier, "password": "Correct-Horse-Battery-1"},
                )

                self.assertRedirects(
                    response,
                    reverse("dashboard"),
                    fetch_redirect_response=False,
                )
                self.client.logout()

    def test_freelancer_login_redirects_to_payout_setup(self):
        self.user.role = User.Role.FREELANCER
        self.user.save(update_fields=["role"])

        response = self.client.post(
            reverse("account_login"),
            {"login": "jordan", "password": "Correct-Horse-Battery-1"},
        )

        self.assertRedirects(
            response,
            reverse("payout_account"),
            fetch_redirect_response=False,
        )

    def test_login_has_password_toggle_reset_link_and_passkey_option(self):
        response = self.client.get(reverse("account_login"))

        self.assertContains(response, "Username or email")
        self.assertContains(response, 'autocomplete="current-password"')
        self.assertContains(response, 'aria-label="Show password"')
        self.assertContains(response, 'x-ref="password"')
        self.assertContains(response, reverse("account_reset_password"))
        self.assertEqual(response.content.count(b"/password/reset/"), 1)
        self.assertContains(response, 'id="passkey_login"')
        self.assertContains(response, 'id="mfa_login"')

    def test_signup_has_mobile_friendly_password_toggles(self):
        response = self.client.get(reverse("account_signup"))

        self.assertContains(response, 'autocomplete="new-password"')
        self.assertEqual(response.content.count(b'x-ref="password"'), 2)
        self.assertContains(response, "Choose an account type")
        self.assertContains(response, "Hire a freelancer and manage milestone payments.")
        self.assertContains(response, "Deliver project work and receive milestone payouts.")
        self.assertEqual(response.content.count(b'type="radio"'), 2)
        self.assertEqual(
            response.content.count(b"Hire a freelancer and manage milestone payments."),
            1,
        )
        self.assertEqual(
            response.content.count(b"Deliver project work and receive milestone payouts."),
            1,
        )
        self.assertContains(response, "Confirm password")
        self.assertContains(response, "Verify your email.")

    def test_authenticated_account_pages_use_footerless_app_shell(self):
        self.client.force_login(self.user)

        response = self.client.get(reverse("account_email"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'id="app-sidebar"')
        self.assertNotContains(response, 'id="footer"')
        self.assertContains(response, "Your email addresses")
        self.assertContains(response, 'name="action_primary"')
        self.assertContains(response, 'name="action_send"')
        self.assertContains(response, 'name="action_remove"')
        self.assertContains(response, 'id="add-email-form"')
        self.assertContains(response, 'name="action_add"')
        self.assertContains(
            response,
            'data-allauth-onload="allauth.account.forms.manageEmailForm"',
        )

    def test_mfa_pages_include_authenticator_and_passkey_setup(self):
        self.client.post(
            reverse("account_login"),
            {"login": "jordan", "password": "Correct-Horse-Battery-1"},
        )

        security_response = self.client.get(reverse("mfa_index"))
        self.assertContains(security_response, "Set up an authenticator")
        self.assertContains(security_response, "Set up a passkey")
        self.assertContains(security_response, "Recovery codes")

        passkey_response = self.client.get(reverse("mfa_add_webauthn"))
        self.assertEqual(passkey_response.status_code, 302)
        self.assertEqual(
            urlparse(passkey_response.url).path,
            reverse("account_reauthenticate"),
        )
        reauthentication_form = self.client.get(passkey_response.url)
        self.assertContains(reauthentication_form, "Confirm it’s you")
        self.assertContains(reauthentication_form, 'aria-label="Show password"')
        reauthenticated = self.client.post(
            passkey_response.url,
            {"password": "Correct-Horse-Battery-1"},
        )
        self.assertEqual(reauthenticated.status_code, 302)
        passkey_response = self.client.get(reverse("mfa_add_webauthn"))
        self.assertEqual(passkey_response.status_code, 200)
        self.assertContains(passkey_response, "Enable passkey sign-in without a password")
        self.assertContains(
            passkey_response,
            'data-allauth-onload="allauth.webauthn.forms.addForm"',
        )
        self.assertNotContains(passkey_response, '<label for="id_credential"')

        totp_response = self.client.get(reverse("mfa_activate_totp"))
        self.assertContains(totp_response, "Authenticator app setup QR code")
        self.assertContains(totp_response, "Verify and activate")

        key_list_response = self.client.get(reverse("mfa_list_webauthn"))
        self.assertContains(key_list_response, "You haven’t added a passkey or security key yet.")

    def test_signup_requires_email_verification_and_preserves_role(self):
        response = self.client.post(
            reverse("account_signup"),
            {
                "username": "newfriend",
                "email": "newfriend@example.com",
                "password1": "Correct-Horse-Battery-1",
                "password2": "Correct-Horse-Battery-1",
                "first_name": "New",
                "last_name": "Friend",
                "role": User.Role.FREELANCER,
            },
        )

        self.assertRedirects(
            response,
            reverse("account_email_verification_sent"),
            fetch_redirect_response=False,
        )
        user = User.objects.get(username="newfriend")
        self.assertEqual(user.role, User.Role.FREELANCER)
        self.assertEqual(user.first_name, "New")
        self.assertFalse(EmailAddress.objects.get(user=user).verified)
        self.assertNotIn("_auth_user_id", self.client.session)
        self.assertEqual(len(mail.outbox), 1)
        verification_sent = self.client.get(reverse("account_email_verification_sent"))
        self.assertContains(verification_sent, "Check your inbox")

    def test_legacy_user_without_verified_email_cannot_log_in(self):
        EmailAddress.objects.filter(user=self.user).delete()

        response = self.client.post(
            reverse("account_login"),
            {"login": "jordan", "password": "Correct-Horse-Battery-1"},
        )

        self.assertEqual(response.status_code, 302)
        self.assertNotIn("_auth_user_id", self.client.session)
        self.assertFalse(EmailAddress.objects.filter(user=self.user, verified=True).exists())
        self.assertEqual(len(mail.outbox), 1)
        confirmation_path = re.search(
            r"https?://[^\s]+",
            mail.outbox[0].body,
        )
        self.assertIsNotNone(confirmation_path)
        confirmation_url = confirmation_path.group().rstrip(".,)")
        confirmation_path = urlparse(confirmation_url).path
        confirmation_page = self.client.get(confirmation_path)
        self.assertContains(confirmation_page, "Confirm your email")
        self.assertContains(confirmation_page, "Confirm email address")
        confirmation_response = self.client.post(confirmation_path)
        self.assertEqual(confirmation_response.status_code, 302)
        self.assertTrue(
            EmailAddress.objects.get(user=self.user).verified,
            f"{confirmation_url} returned {confirmation_response.status_code}",
        )
        self.assertIn("_auth_user_id", self.client.session)

    def test_password_reset_and_mfa_routes_are_available(self):
        reset_response = self.client.get(reverse("account_reset_password"))
        self.assertEqual(reset_response.status_code, 200)
        reset_request_response = self.client.post(
            reverse("account_reset_password"),
            {"email": self.user.email},
        )
        self.assertRedirects(
            reset_request_response,
            reverse("account_reset_password_done"),
            fetch_redirect_response=False,
        )
        self.assertEqual(len(mail.outbox), 1)
        reset_link = re.search(r"https?://[^\s]+", mail.outbox[0].body)
        self.assertIsNotNone(reset_link)
        reset_path = urlparse(reset_link.group().rstrip(".,)")).path
        reset_start = self.client.get(reset_path)
        self.assertEqual(reset_start.status_code, 302)
        reset_path = reset_start.url
        reset_form = self.client.get(reset_path)
        self.assertContains(reset_form, 'aria-label="Show password"')
        password_reset_response = self.client.post(
            reset_path,
            {
                "password1": "Secure-Lantern-Vault-2026!",
                "password2": "Secure-Lantern-Vault-2026!",
            },
        )
        self.assertRedirects(
            password_reset_response,
            reverse("account_reset_password_from_key_done"),
            fetch_redirect_response=False,
        )
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password("Secure-Lantern-Vault-2026!"))

        self.client.post(
            reverse("account_login"),
            {"login": "jordan", "password": "Secure-Lantern-Vault-2026!"},
        )
        change_password_response = self.client.get(reverse("account_change_password"))
        self.assertContains(change_password_response, 'aria-label="Show password"')
        self.assertContains(change_password_response, "querySelector")

        mfa_response = self.client.get(reverse("mfa_index"))
        self.assertEqual(mfa_response.status_code, 200)
        self.assertContains(mfa_response, "Authenticator app")
        self.assertContains(mfa_response, "Passkeys and security keys")
        self.assertContains(mfa_response, "/2fa/webauthn/add/")
