import re
from smtplib import SMTPException
from unittest.mock import patch

from allauth.account.models import EmailAddress
from allauth.account.signals import email_confirmed, user_signed_up
from django.contrib.auth import get_user_model
from django.core import mail
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse

from .models import Customer

User = get_user_model()

# What production looks like once it can send email.
with_email = override_settings(EMAIL_IS_SET_UP=True, ACCOUNT_EMAIL_VERIFICATION="optional")
without_email = override_settings(EMAIL_IS_SET_UP=False, ACCOUNT_EMAIL_VERIFICATION="none")


@with_email
class SignupTests(TestCase):
    """Signup creates the Customer, but must not touch Stripe yet -- the email
    has not been confirmed at that point."""

    @patch("helpers.billing.create_customer", return_value="cus_test123")
    def test_signup_creates_unconfirmed_customer_without_calling_stripe(self, mock_create):
        user = User.objects.create_user("alice", email="alice@example.com")
        user_signed_up.send(sender=User, request=None, user=user)

        customer = Customer.objects.get(user=user)
        self.assertEqual(customer.init_email, "alice@example.com")
        self.assertFalse(customer.init_email_confirmed)
        self.assertIsNone(customer.stripe_id)
        mock_create.assert_not_called()

    @patch("helpers.billing.create_customer", return_value="cus_test123")
    def test_signup_signal_is_idempotent(self, mock_create):
        """Regression: a second creation path raised IntegrityError on the
        OneToOne, which broke registration entirely."""
        user = User.objects.create_user("bob", email="bob@example.com")

        user_signed_up.send(sender=User, request=None, user=user)
        user_signed_up.send(sender=User, request=None, user=user)

        self.assertEqual(Customer.objects.filter(user=user).count(), 1)


@with_email
class EmailConfirmedTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("carol", email="carol@example.com")
        self.customer = Customer.objects.create(
            user=self.user, init_email="carol@example.com", init_email_confirmed=False
        )
        self.address = EmailAddress.objects.create(
            user=self.user, email="carol@example.com", verified=True, primary=True
        )

    def confirm(self):
        email_confirmed.send(sender=None, request=None, email_address=self.address)

    @patch("helpers.billing.create_customer", return_value="cus_test123")
    def test_confirming_email_creates_the_stripe_customer(self, mock_create):
        self.confirm()

        self.customer.refresh_from_db()
        self.assertTrue(self.customer.init_email_confirmed)
        self.assertEqual(self.customer.stripe_id, "cus_test123")

    @patch("helpers.billing.create_customer", return_value="cus_test123")
    def test_user_identity_is_sent_to_stripe_as_metadata(self, mock_create):
        self.confirm()

        mock_create.assert_called_once_with(
            email="carol@example.com",
            metadata={"user_id": self.user.pk, "username": "carol"},
            raw=False,
        )

    @patch("helpers.billing.create_customer", return_value="cus_test123")
    def test_confirming_twice_does_not_create_a_second_stripe_customer(self, mock_create):
        self.confirm()
        self.confirm()

        self.assertEqual(mock_create.call_count, 1)

    @patch("helpers.billing.create_customer", side_effect=RuntimeError("stripe is down"))
    def test_stripe_failure_still_records_the_confirmation(self, mock_create):
        with self.assertLogs("customers.models", level="ERROR"):
            self.confirm()

        self.customer.refresh_from_db()
        self.assertTrue(self.customer.init_email_confirmed)
        self.assertIsNone(self.customer.stripe_id)


    @patch("helpers.billing.create_customer", return_value="cus_test123")
    def test_confirming_does_not_confirm_another_user_with_the_same_email(self, mock_create):
        other = User.objects.create_user("mallory", email="carol@example.com")
        other_customer = Customer.objects.create(user=other, init_email="carol@example.com")

        self.confirm()

        other_customer.refresh_from_db()
        self.assertFalse(other_customer.init_email_confirmed)


@with_email
class CustomerSaveTests(TestCase):
    @patch("helpers.billing.create_customer", return_value="cus_test123")
    def test_unconfirmed_customer_never_reaches_stripe(self, mock_create):
        user = User.objects.create_user("dave", email="dave@example.com")
        Customer.objects.create(user=user, init_email=user.email, init_email_confirmed=False)
        mock_create.assert_not_called()

    @patch("helpers.billing.create_customer", return_value="cus_test123")
    def test_str(self, mock_create):
        user = User.objects.create_user("erin", email="erin@example.com")
        self.assertEqual(str(Customer.objects.create(user=user)), "erin")


@with_email
@override_settings(STORAGES={
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
})
class SignupPageTests(TestCase):
    """Goes through the real signup form, not only the signal."""

    def setUp(self):
        # allauth limits how often it emails one address, and counts in the cache.
        cache.clear()

    def sign_up(self):
        return self.client.post(reverse("account_signup"), {
            "email": "frank@example.com", "username": "frank",
            "password1": "S3cure-pass-99", "password2": "S3cure-pass-99",
        })

    @patch("helpers.billing.create_customer", return_value="cus_test123")
    def test_sign_up_then_confirm_the_email(self, mock_create):
        self.assertEqual(self.sign_up().status_code, 302)
        link = re.search(r"/accounts/confirm-email/\S+", mail.outbox[0].body)[0]
        self.client.post(link)
        self.assertEqual(Customer.objects.get().stripe_id, "cus_test123")

    def test_mail_server_down_does_not_break_signup(self):
        with (
            patch("django.core.mail.EmailMessage.send", side_effect=SMTPException("down")),
            self.assertLogs("customers.adapter", level="ERROR"),
        ):
            self.assertEqual(self.sign_up().status_code, 302)
        self.assertTrue(Customer.objects.filter(user__username="frank").exists())

    @without_email
    @patch("helpers.billing.create_customer", return_value="cus_test123")
    def test_without_email_nobody_is_told_to_wait_for_one(self, mock_create):
        self.sign_up()
        page = self.client.get(reverse("links"))
        self.assertNotContains(page, "email sent")
        self.assertEqual(mail.outbox, [])
        # They can pay without confirming, because they never could confirm.
        self.assertEqual(Customer.objects.get().stripe_id, "cus_test123")
        self.assertNotContains(self.client.get(reverse("account_email")), "confirmation link")
        self.client.logout()
        self.assertContains(
            self.client.get(reverse("account_reset_password")), "cannot send email yet"
        )

    def test_password_reset_form_is_there_when_email_works(self):
        self.assertContains(self.client.get(reverse("account_reset_password")), 'name="email"')

    def ask_for_reset_link(self):
        User.objects.create_user("gina", "gina@example.com", "S3cure-pass-99")
        self.client.post(reverse("account_reset_password"), {"email": "gina@example.com"})
        return re.search(r"/accounts/password/reset/key/\S+", mail.outbox[0].body)[0]

    def test_reset_link_works_once_and_then_explains_itself(self):
        link = self.ask_for_reset_link()
        form_url = self.client.get(link).url
        done = self.client.post(
            form_url, {"password1": "N3w-pass-word", "password2": "N3w-pass-word"}, follow=True
        )
        self.assertContains(done, "Your password is changed")
        self.assertTrue(User.objects.get().check_password("N3w-pass-word"))
        # The used link must not show a form whose button cannot work.
        used = self.client.get(link)
        self.assertContains(used, "This link no longer works")
        self.assertNotContains(used, "password1")

    def ask_as(self, ip):
        return self.client.post(
            reverse("account_reset_password"), {"email": f"x{ip}@example.com"},
            headers={"X-Real-IP": ip},
        )

    @override_settings(
        ALLAUTH_TRUSTED_CLIENT_IP_HEADER="X-Real-IP",
        ACCOUNT_RATE_LIMITS={"reset_password": "2/m/ip"},
    )
    def test_one_visitor_cannot_use_up_the_limit_of_another(self):
        for _ in range(2):
            self.assertEqual(self.ask_as("203.0.113.1").status_code, 302)
        blocked = self.ask_as("203.0.113.1")
        self.assertContains(blocked, "Please wait a minute", status_code=429)
        self.assertEqual(self.ask_as("203.0.113.2").status_code, 302)
