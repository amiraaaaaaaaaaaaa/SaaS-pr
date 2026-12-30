from unittest.mock import patch

from allauth.account.models import EmailAddress
from allauth.socialaccount.models import SocialAccount
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse

User = get_user_model()

PROVIDERS = {"github": {"APPS": [{"client_id": "id", "secret": "secret"}]}}


@override_settings(SOCIALACCOUNT_PROVIDERS=PROVIDERS, STORAGES={
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
})
class GitHubSignInTests(TestCase):
    """The whole sign-in, with only the calls to github.com replaced."""

    def setUp(self):
        cache.clear()

    def sign_in(self, email, verified=True):
        start = self.client.post(reverse("github_login"))
        state = dict(p.split("=") for p in start.url.split("?")[1].split("&"))["state"]
        github = "allauth.socialaccount.providers.github.views.GitHubOAuth2Adapter"
        token = "allauth.socialaccount.providers.oauth2.client.OAuth2Client.get_access_token"
        emails = [{"email": email, "primary": True, "verified": verified}]
        with (
            patch(token, return_value={"access_token": "t"}),
            patch(f"{github}.get_emails", return_value=emails),
            patch("allauth.socialaccount.adapter.DefaultSocialAccountAdapter.get_requests_session") as http,
        ):
            http.return_value.__enter__.return_value.get.return_value.json.return_value = {
                "id": 7, "login": "octo", "email": email,
            }
            return self.client.get(reverse("github_callback"), {"code": "c", "state": state})

    def make_user(self, confirmed=True):
        user = User.objects.create_user("hana", "hana@example.com", "S3cure-pass-99")
        EmailAddress.objects.create(user=user, email=user.email, primary=True, verified=confirmed)
        return user

    @patch("helpers.billing.create_customer", return_value="cus_test123")
    def test_new_person_gets_an_account(self, _):
        self.assertRedirects(self.sign_in("new@example.com"), reverse("links"))
        self.assertEqual(User.objects.get().username, "octo")

    def test_same_confirmed_email_opens_the_existing_account(self):
        user = self.make_user()
        self.assertRedirects(self.sign_in("hana@example.com"), reverse("links"))
        self.assertEqual(int(self.client.session["_auth_user_id"]), user.pk)
        self.assertEqual(SocialAccount.objects.get().user, user)
        user.refresh_from_db()
        self.assertTrue(user.check_password("S3cure-pass-99"))

    def test_email_that_github_did_not_confirm_opens_nothing(self):
        """Otherwise anyone could type a stranger's email on GitHub and get in."""
        self.make_user()
        self.sign_in("hana@example.com", verified=False)
        self.assertNotIn("_auth_user_id", self.client.session)
        self.assertFalse(SocialAccount.objects.exists())

    def test_stranger_who_took_the_email_first_loses_the_password(self):
        user = self.make_user(confirmed=False)
        self.sign_in("hana@example.com")
        user.refresh_from_db()
        self.assertFalse(user.has_usable_password())
